"""
Wolfex Assistant - Web answers connector
The lookups themselves are in web_lookup.py. It only reads. It starts turned on, because
without it Wolfex has no way to answer a question about something current.
"""

import web_lookup
from actions import Action
from connectors import Connector

CONNECTOR = Connector(
    id="web",
    name="Web answers",
    description="Looks up shares, news, people, companies, Wikipedia and other facts, and explains the "
                "answer in the chat. Uses the AI model you picked: Claude or Gemini search the web and may charge a "
                "little per search. The model on this PC reads only Wikipedia.",
    actions=(
        Action("web_search",
               "Look a question up on the web and answer it. Use it for any question about facts that change or "
               "that you aren't sure of: shares and stock markets, prices of gold or fuel, news, people, "
               "companies, places, history, sport, weather, Wikipedia, or what a word or term means. Also use it "
               "whenever the user says to search. Not for buying products or tickets.",
               web_lookup.web_search,
               {"question": {"type": "string", "description":
                             "The full question, with names filled in from the conversation"},
                "purpose": {"type": "string", "enum": ["explain", "suggest"], "description":
                            "suggest when the user tells a plan, such as wanting to invest, and could use "
                            "options. Otherwise explain"}},
               optional=("purpose",), outside=True, harmless=True),
        Action("web_sources", "Show the web pages behind the last web answer, only when the user asks for them.",
               web_lookup.show_sources, outside=True, harmless=True),
    ),
    examples='"infosys share price enna?" -> web_search(question=infosys share price)\n'
             '"mutual fund na enna?" -> web_search(question=mutual fund meaning)\n'
             '"I want to invest 5000 a month" -> web_search(question=ways to invest 5000 a month, purpose=suggest)\n'
             '"who founded zoho?" -> web_search(question=who founded zoho)\n'
             '"tell me about the chola empire" -> web_search(question=chola empire)',
    match=web_lookup.parse_request,
    starts_on=True)
