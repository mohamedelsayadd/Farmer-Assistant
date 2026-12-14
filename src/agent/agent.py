import json
import logging
from datetime import date
from typing import Any

import httpx
from agents import (
    Agent,
    ModelSettings,
    OpenAIChatCompletionsModel,
    RunContextWrapper,
    StopAtTools,
    TResponseInputItem,
    handoff,
)
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

from agent.prompts import SYSTEM_PROMPT
from agent.support_prompts import FLOW_END_REPLIES, SUPPORT_PROMPT
from agent.tools import SUPPORT_TOOLS, TOOLS, AgentContext, fetch_devices_status
from core.config import get_settings
from memory.redis_memory import MemoryMessage
from models.schemas.chat import UploadedImage

IMAGE_ATTACHMENT_MARKER = "[The user attached a plant image with this message.]"
MAX_TOOL_ROUNDS = 4
FALLBACK_RESPONSE = "معلش، مش قادر أوصل لإجابة واضحة دلوقتي."
FARMER_AGENT_NAME = "Farmer Assistant"
SUPPORT_AGENT_NAME = "Customer Support Agent"

logger = logging.getLogger(__name__)

settings = get_settings()

# OpenAI-compatible chat model (vLLM/Qwen) over the Chat Completions API.
client = AsyncOpenAI(base_url=settings.llm_base_url, api_key=settings.llm_api_key)
model = OpenAIChatCompletionsModel(model=settings.llm_model, openai_client=client)
model_settings = ModelSettings(
    temperature=settings.llm_temperature,
    max_tokens=settings.llm_max_tokens,
    top_p=settings.llm_top_p,
    extra_body={
        "top_k": settings.llm_top_k,
        "chat_template_kwargs": {"enable_thinking": settings.llm_enable_thinking},
    },
)


def system_prompt() -> str:
    # Rebuilt per request so relative Arabic dates ("امبارح", "آخر أسبوع") resolve against today.
    return (
        f"{SYSTEM_PROMPT}\n\n"
        f"تاريخ النهاردة: {date.today().isoformat()}. استخدم التاريخ ده عشان تفهم عبارات زي امبارح، "
        "آخر أسبوع، آخر 3 أسابيع، آخر فترة، من يومين، يوم الأحد اللي فات، ومن شهر 1 لشهر 5."
    )


def support_prompt() -> str:
    # Today's date lets the agent tell whether a manual 4G renewal date has passed.
    return f"{SUPPORT_PROMPT}\n\nToday's date: {date.today().isoformat()}."


def instructions(ctx: RunContextWrapper[AgentContext], agent: Agent[AgentContext]) -> str:
    return system_prompt()


async def support_instructions(ctx: RunContextWrapper[AgentContext], agent: Agent[AgentContext]) -> str:
    # Tool results are not kept in chat memory, so re-show the last device status from the
    # tool cache: later support turns continue the flow from it instead of guessing.
    context = ctx.context
    status = await context.tool_cache.get(
        conversation_id=context.conversation_id, tool_name="get_devices_status", arguments={}
    )
    prompt = support_prompt()
    device = await context.tool_cache.get(
        conversation_id=context.conversation_id, tool_name=SUPPORT_DEVICE_CACHE_KEY, arguments={}
    )
    if isinstance(device, dict) and device.get("device_name"):
        prompt += (
            f"\n\n# Device under discussion\n\n{device['device_name']}\n"
            "This is the device the conversation was about when it was transferred to you: treat it as "
            "identified in Step 1 and do not ask for the device name."
        )
    if status is None:
        return prompt
    # Compact JSON: this payload is re-sent on every support turn.
    compact_status = json.dumps(status, ensure_ascii=False, separators=(",", ":"))
    return f"{prompt}\n\n# Device status already checked in this conversation\n\n{compact_status}"


# Tool-cache entry holding the device the farmer agent named at handoff; kept across support turns.
SUPPORT_DEVICE_CACHE_KEY = "support_device"


class SupportHandoffInput(BaseModel):
    device_name: str | None = Field(
        default=None,
        description=(
            "Exact name of the device the conversation is about (named by the user, picked by number from a "
            "device list, or whose readings were just reported). null if no device was discussed."
        ),
    )


def _record_handoff(context: AgentContext, from_agent: str, to_agent: str) -> None:
    context.handed_off = True
    logger.info(
        "agent_handoff conversation_id=%s from_agent=%s to_agent=%s", context.conversation_id, from_agent, to_agent
    )


def no_handoff_yet(ctx: RunContextWrapper[AgentContext], agent: Any) -> bool:
    # At most one handoff per request: after one, the receiving agent answers the user itself.
    return not ctx.context.handed_off


def support_handoff_enabled(ctx: RunContextWrapper[AgentContext], agent: Any) -> bool:
    # Images always stay with the farmer: support never receives them.
    return ctx.context.image is None and no_handoff_yet(ctx, agent)


async def remember_support_device(ctx: RunContextWrapper[AgentContext], handoff_input: SupportHandoffInput) -> None:
    context = ctx.context
    _record_handoff(context, FARMER_AGENT_NAME, SUPPORT_AGENT_NAME)
    # The support model doesn't reliably infer the device from history (e.g. the user typed "8" from a list),
    # so the farmer agent passes it explicitly and support_instructions shows it. A handoff without a device
    # is a new problem, so it clears the device saved by an earlier handoff.
    device_name = (handoff_input.device_name or "").strip() or None
    await context.tool_cache.set(
        conversation_id=context.conversation_id,
        tool_name=SUPPORT_DEVICE_CACHE_KEY,
        arguments={},
        result={"device_name": device_name},
    )
    # Support needs the connectivity fields from its first message; the model skips the status tool too often.
    try:
        await fetch_devices_status(context)
    except (ValueError, httpx.HTTPError):
        logger.exception("support_status_prefetch_failed conversation_id=%s", context.conversation_id)


async def return_to_farmer(ctx: RunContextWrapper[AgentContext]) -> None:
    _record_handoff(ctx.context, SUPPORT_AGENT_NAME, FARMER_AGENT_NAME)


support_agent = Agent[AgentContext](
    name=SUPPORT_AGENT_NAME,
    handoff_description=(
        "Handles device connectivity (WiFi/4G, power, indicator light, 'is my device connected?', "
        "'how do I check the connection?'), problems with devices or sensors, abnormal or missing readings, "
        "and data-package/SIM renewal problems, even vague ones like 'I have a problem with my device'. "
        "Not for viewing readings, account questions, or configuration how-to questions."
    ),
    instructions=support_instructions,
    tools=SUPPORT_TOOLS,
    model=model,
    model_settings=model_settings,
)

# The farmer agent routes support problems to support_agent by handoff (not as a tool).
farmer_agent = Agent[AgentContext](
    name=FARMER_AGENT_NAME,
    instructions=instructions,
    tools=TOOLS,
    handoffs=[
        handoff(
            support_agent,
            input_type=SupportHandoffInput,
            on_handoff=remember_support_device,
            is_enabled=support_handoff_enabled,
        )
    ],
    # The device-choice list is built in code and sent as is: the model never writes device names.
    tool_use_behavior=StopAtTools(stop_at_tool_names=["ask_device_choice"]),
    model=model,
    model_settings=model_settings,
)
# Support hands anything outside the support flow back to the farmer (assigned here: the handoffs are circular).
support_agent.handoffs = [handoff(farmer_agent, on_handoff=return_to_farmer, is_enabled=no_handoff_yet)]

AGENTS_BY_NAME = {agent.name: agent for agent in (farmer_agent, support_agent)}


def starting_agent(history: list[MemoryMessage], has_image: bool = False) -> Agent[AgentContext]:
    # Each request resumes at the agent that wrote the last reply, so a support follow-up stays with support,
    # except after a reply that ends the support flow: the farmer handles what comes next (and hands off again).
    # An image always starts at the farmer, which owns plant diagnosis.
    if has_image:
        return farmer_agent
    for item in reversed(history):
        if item["role"] == "assistant":
            if any(reply in item["content"] for reply in FLOW_END_REPLIES):
                return farmer_agent
            return AGENTS_BY_NAME.get(item.get("agent", ""), farmer_agent)
    return farmer_agent


def build_messages(
    history: list[MemoryMessage],
    user_message: str,
    image: UploadedImage | None = None,
) -> list[TResponseInputItem]:
    messages: list[TResponseInputItem] = [{"role": item["role"], "content": item["content"]} for item in history]
    if image is not None:
        user_message = f"{user_message}\n\n{IMAGE_ATTACHMENT_MARKER}"
    messages.append({"role": "user", "content": user_message})
    return messages


def strip_thinking(content: Any) -> Any:
    if not isinstance(content, str) or "</think>" not in content:
        return content
    return content.rsplit("</think>", maxsplit=1)[-1].strip()
