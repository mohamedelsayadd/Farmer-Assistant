from agent.agent import build_messages, support_prompt, system_prompt
from agent.prompts import SYSTEM_PROMPT
from agent.support_prompts import FLOW_END_REPLIES, SUPPORT_PROMPT


def test_build_messages_keeps_history_as_plain_turns_without_system_or_tool_context() -> None:
    messages = build_messages(
        history=[
            {"role": "user", "content": "درجة الحرارة كام؟"},
            {"role": "assistant", "content": "درجة الحرارة ٢٢."},
        ],
        user_message="والرطوبة؟",
    )

    assert messages == [
        {"role": "user", "content": "درجة الحرارة كام؟"},
        {"role": "assistant", "content": "درجة الحرارة ٢٢."},
        {"role": "user", "content": "والرطوبة؟"},
    ]


def test_system_prompt_injects_current_date() -> None:
    assert "تاريخ النهاردة:" in system_prompt()


def test_system_prompt_restricts_answers_to_agriculture_and_device_readings() -> None:
    prompt = system_prompt()

    assert "Only answer questions about agriculture" in prompt
    assert "Any message about agriculture or viewing this user's farm/device readings is in scope" in prompt
    assert "they always go to the Customer Support Agent; never answer them yourself" in prompt
    assert "Refuse any question outside agriculture, devices, or farm/device readings" in prompt
    assert "any account question or device/account configuration how-to" in prompt


OUT_OF_SCOPE_AR = (
    "آسف، مقدرش أساعد حضرتك في الموضوع ده، لأنه خارج اختصاصي. أقدر أساعدك بس في المواضيع الزراعية، "
    "وقراءات مزرعتك، وأمراض النباتات، ومشاكل اتصال الأجهزة أو قراءاتها."
)
OUT_OF_SCOPE_EN = (
    "Sorry, I can't help with that, as it's outside my scope. I can only help with agriculture, your farm "
    "readings, plant diseases, and problems with your devices' connectivity or readings."
)


def test_both_prompts_use_the_new_out_of_scope_reply() -> None:
    for prompt in (system_prompt(), support_prompt()):
        assert "Out-of-Scope Reply" in prompt
        assert OUT_OF_SCOPE_AR in prompt
        assert OUT_OF_SCOPE_EN in prompt
        assert "آسف، مقدرش أرد على سؤالك" not in prompt
        assert "Sorry, I can't answer that." not in prompt


def test_system_prompt_sets_response_language_and_blocks_pre_2026_readings() -> None:
    prompt = system_prompt()

    assert "Decide the reply language only from the text the user actually typed" in prompt
    assert "If the user's own text is fully English, reply entirely in English" in prompt
    assert "Arabic or mixed Arabic/English" in prompt
    assert "Ignore, when deciding the language" in prompt
    assert "Understand user messages in Arabic or English" in prompt
    assert "What are the latest readings?" in prompt
    assert "Give me a summary for last week" in prompt
    assert "Never answer or call tools for readings before 2026-01-01" in prompt
    assert "القراءات قبل 2026 غير متاحة." in prompt
    assert "Readings from before 2026 are not available." in prompt


def test_system_prompt_answers_capability_help_question() -> None:
    prompt = system_prompt()

    assert "تقدر تساعدني ازاي؟" in prompt
    assert "أقدر أساعدك في أربع حاجات أساسية:" in prompt
    assert "I can help you with four main things:" in prompt
    assert "تشخيص مشاكل النبات" in prompt
    assert "قراءات المزرعة" in prompt
    assert "استشارات زراعية" in prompt
    assert "Agricultural advice" in prompt
    assert "مشاكل اتصال الأجهزة أو قراءاتها" in prompt
    assert "Device connectivity or readings problems" in prompt


def test_system_prompt_answers_general_agriculture_questions_without_tools() -> None:
    prompt = system_prompt()

    assert "General agricultural knowledge — answer from your own knowledge, no tools" in prompt
    assert "Never refuse an agriculture question just because" in prompt
    assert "A general agriculture question never requires a tool call" in prompt
    assert "Only reach for a tool when the user asks about their own devices" in prompt
    assert "General agricultural knowledge needs no tools." in prompt


def test_system_prompt_asks_for_clarification_on_unclear_follow_ups() -> None:
    prompt = system_prompt()

    assert 'If a short follow-up like "امتى", "ازاي", "فين", or "كام" is unclear' in prompt
    assert "ask one short clarification question instead of guessing" in prompt


def test_system_prompt_uses_story_style_for_day_level_historical_answers() -> None:
    prompt = system_prompt()

    assert "answer as a short chronological story" in prompt
    assert "using the actual timestamps and readings" in prompt
    assert "Never invent events or causes" in prompt


def test_system_prompt_hands_off_reported_support_problems() -> None:
    prompt = system_prompt()

    assert "# Customer Support Handoff" in prompt
    assert "reports a problem, however vague" in prompt
    assert "whether or not the message names a device, sensor, or reading" in prompt
    assert '"جهاز X مش بيبعت أي قراءات"' in prompt
    assert '"عندي مشكلة في جهازي"' in prompt
    assert "Asking for readings is not a problem report; reporting a problem with readings is." in prompt
    assert '"هاتلي قراءات الجهاز"' in prompt
    assert "A support conversation already started in the conversation history" in prompt
    assert "answers the support agent's last question" in prompt
    assert "A tool result alone never starts a support transfer" in prompt
    assert "Requests for current or past readings always stay with you" in prompt
    assert "Never answer it with the out-of-scope refusal" in prompt
    assert "The only way to transfer is to call `transfer_to_customer_support_agent`" in prompt
    assert "Problem reports are never refused" in prompt
    assert prompt.index("# Customer Support Handoff") < prompt.index("# Source of Truth")


def test_system_prompt_routes_connectivity_to_support_but_not_account_or_configuration() -> None:
    prompt = system_prompt()

    for example in ('"ازاي اتأكد من الاتصال"', '"الكهربا فاصلة؟"', '"الجهاز متصل ولا لأ؟"', '"اللمبة مش منورة"', '"القراءات طالعة غريبة"'):
        assert example in prompt
    assert "Never transfer these; reply with exactly the Out-of-Scope Reply instead" in prompt
    assert '"إزاي أحوّل الجهاز لواي فاي؟"' in prompt
    assert "never explain how to check the connection, power, or indicator light" in prompt
    assert "write no text in that message" in prompt
    assert "مش عارف أدخل على حسابي" not in prompt


def test_system_prompt_lets_code_build_the_device_choice_list() -> None:
    prompt = system_prompt()

    assert "call `ask_device_choice` only" in prompt
    assert "Never write a device list or device names yourself." in prompt
    assert "1. [device name]" not in prompt


def test_system_prompt_asks_for_image_attachment_when_missing() -> None:
    assert "ask them to send the plant image again as an attachment" in system_prompt()


def test_handoff_prompts_pass_device_and_continue_without_greeting() -> None:
    assert "set `device_name` to the exact name of the device the conversation is about" in system_prompt()
    prompt = support_prompt()
    assert "never greet the user, introduce yourself" in prompt
    assert 'If a "Device under discussion" section is shown' in prompt


def test_farmer_and_support_prompts_are_separate() -> None:
    assert SUPPORT_PROMPT not in SYSTEM_PROMPT
    assert "# ReNile Customer Support" not in system_prompt()
    assert "# ReNile Assistant" not in support_prompt()


def test_support_prompt_hands_non_support_messages_back_to_farmer() -> None:
    prompt = support_prompt()

    assert "# Leaving Support" in prompt
    assert "call transfer_to_farmer_assistant immediately and write nothing yourself" in prompt
    assert "The only way to hand back is to call `transfer_to_farmer_assistant`" in prompt
    assert "Short answers to your last support question" in prompt
    assert "never transfer those back" in prompt


def test_support_prompt_identifies_device_before_status_check() -> None:
    prompt = support_prompt()

    assert "Today's date:" in prompt
    assert "Look for the device name or ID anywhere in the conversation, including the message that started this transfer" in prompt
    assert "do not ask for it again" in prompt
    assert "Do not call get_devices_status until the device is identified" in prompt
    assert "If a device status already checked in this conversation is shown at the end of this prompt" in prompt
    assert "do not call get_devices_status again" in prompt
    assert "ممكن تقولي اسم الجهاز؟" in prompt
    assert "Never guess." in prompt


def test_support_prompt_sensor_problem_skips_connection_and_power_checks() -> None:
    prompt = support_prompt()

    assert "A. Sensor problem" in prompt
    assert "Do NOT ask about WiFi, renewal, power, or the indicator light" in prompt
    assert "that the sensor is not sending readings, then go to Step 7." in prompt
    assert "B. Device problem" in prompt


def test_support_prompt_orders_connection_checks_before_power() -> None:
    prompt = support_prompt()

    steps = ["# Step 1.", "# Step 2.", "# Step 3. WIFI device", "# Step 4. 4G device", "# Step 5. Power check", "# Step 6.", "# Step 7."]
    positions = [prompt.index(step) for step in steps]
    assert positions == sorted(positions)
    assert "same username and password that the device was previously connected to" in prompt
    assert "Do not ask about power before this question is answered" in prompt
    assert 'connectivityRenewType "automatic": skip the renewal-date check and continue to Step 5' in prompt
    assert "If the expiration date has passed, reply with the Recharge Reply. STOP the flow." in prompt
    assert "Is the device receiving power properly, and is the indicator light on?" in prompt
    assert "Only if the user confirms BOTH" in prompt


def test_support_prompt_registers_complaint_before_final_reply() -> None:
    prompt = support_prompt()

    assert "# Step 7. Register the complaint" in prompt
    assert "Only reached from Step 2A or Step 6" in prompt
    assert "تحب نسجل شكوى لفريق ReNile عشان يتابع المشكلة مع حضرتك؟ لو موافق، ابعتلي اسم حضرتك ورقم الموبايل للتواصل." in prompt
    assert "Would you like us to register a complaint so the ReNile team can follow up" in prompt
    assert "Never register a complaint without the user's consent." in prompt
    assert "If the user declines" in prompt
    assert "Call register_complaint once" in prompt
    assert "Never call register_complaint until the user has agreed and has written their name and phone number" in prompt
    assert "In the turn where you ask for consent or contact details, call no tool." in prompt
    assert '"missing": "name_and_phone", ask for the name and mobile number again' in prompt


def test_support_prompt_splits_sensor_problems_into_no_readings_and_out_of_range() -> None:
    prompt = support_prompt()

    assert "Sensor not sending readings:" in prompt
    assert "Readings out of range:" in prompt
    assert "may mean the sensor needs calibration" in prompt
    assert '"invalid_field": "phone", ask for the phone number again only' in prompt
    assert "whether \"registered\" is true or false, reply with the Final Support Reply only" in prompt
    assert "AND the indicator light is on, go to Step 7." in prompt


def test_support_prompt_refuses_requests_outside_its_role_before_the_flow() -> None:
    prompt = support_prompt()

    assert "# Account problems" not in prompt
    assert "# Outside Your Role" in prompt
    assert prompt.index("# Outside Your Role") < prompt.index("# Step 1.")
    assert '"محدش بيرد عليا منهم؟"' in prompt
    assert "Never invent options, teams, transfers, or actions that do not exist" in prompt
    assert "If `transfer_to_farmer_assistant` is not available to you for this message" in prompt
    assert "Once the user has declined the complaint, nothing is pending" in prompt


def test_support_prompt_ends_the_flow_on_a_declined_complaint() -> None:
    prompt = support_prompt()

    assert "If the user declines, reply with exactly the Out-of-Scope Reply and call no tool. The flow is over." in prompt
    assert "never ask for consent, name, or phone again" in prompt
    assert "if the user later explicitly asks to register a complaint" in prompt
    assert "Ask the consent question only once per complaint attempt" in prompt


def test_support_prompt_uses_the_prefetched_status() -> None:
    prompt = support_prompt()

    assert "call get_devices_status only if no status is shown" in prompt
    assert "call get_devices_status now" not in prompt


def test_support_prompt_repeats_the_pending_question_on_off_topic_answers() -> None:
    prompt = support_prompt()

    assert "If the current message does not answer your pending question" in prompt
    assert "repeat that same question" in prompt
    assert "never give the Final Support Reply early" in prompt


def test_support_prompt_asks_connectivity_when_unknown_and_handles_missing_4g_fields() -> None:
    prompt = support_prompt()

    assert 'connectivityType null or missing' in prompt
    assert "الجهاز متوصل بالواي فاي ولا بشريحة 4G؟" in prompt
    assert "Is the device connected over WiFi or a 4G SIM?" in prompt
    assert "If connectivityRenewType or expiration_date is missing, continue to Step 5." in prompt
    assert "renewal fields apply only to 4G" in prompt
    assert "even if the device has only one sensor" in prompt


def test_support_prompt_has_fixed_replies_in_both_languages() -> None:
    prompt = support_prompt()

    assert "شكرًا لحضرتك، تم تسجيل الشكوى، وحد من فريق رينايل هيتواصل معاك خلال 48 ساعة إن شاء الله." in prompt
    assert "Thank you. Your complaint has been registered, and someone from the ReNile team will contact you within 48 hours." in prompt
    assert "تاريخ تجديد باقة الجهاز انتهى، ومحتاج تشحن الباقة." in prompt
    assert "The renewal date has expired. You need to recharge the package." in prompt
    assert "Decide the reply language only from the text the user actually typed" in prompt
    for reply in FLOW_END_REPLIES:
        assert reply in SUPPORT_PROMPT


def test_support_prompt_has_fixed_power_and_wifi_replies_that_keep_the_flow_open() -> None:
    from agent.support_prompts import SUPPORT_PROMPT

    assert "reply with exactly the Power Reply. This answers your question; it is never out of scope." in SUPPORT_PROMPT
    assert "reply with exactly the WiFi Reply. This answers your question; it is never out of scope." in SUPPORT_PROMPT
    assert "وصّل الكهربا للجهاز كويس واتأكد إن اللمبة بتاعته منورة، وبلغني لما تنور." in SUPPORT_PROMPT
    assert "go to Step 7, even if they also ask what to do now." in SUPPORT_PROMPT
    assert "The flow stops here." not in SUPPORT_PROMPT
