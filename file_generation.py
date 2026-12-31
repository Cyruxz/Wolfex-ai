"""
Wolfex Assistant - File Generation
Detects requests like "create a python script that sorts a list" or "make a
powerpoint about climate change" and orchestrates: asking the AI brain to write
the actual content, then saving it as a real file using file_tools.py.
"""

import re
import json

from file_tools import create_text_file, create_word_doc, create_powerpoint, create_excel
import ai_model
from config import LOCAL_LLM_BASE_URL, LOCAL_LLM_MODEL, GEMINI_MODEL

CODE_EXTENSIONS = {
    "python": ".py", "javascript": ".js", "html": ".html", "css": ".css",
    "java": ".java", "c++": ".cpp", "sql": ".sql", "text": ".txt", "markdown": ".md",
}

TRIGGER_PATTERN = re.compile(
    r"(?:create|make|write|generate)\s+(?:a |an |me a |me an )?"
    r"(python|javascript|html|css|java|c\+\+|sql|text|markdown|word document|word doc|"
    r"document|powerpoint|ppt|presentation|excel|spreadsheet)\s*"
    r"(?:file |script |code )?"
    r"(?:called |named |titled |about |for |on )?(.+)",
    re.IGNORECASE
)


def _call_llm_for_content(prompt: str) -> str:
    """Makes a dedicated, one-off call to the configured LLM (local or cloud) to
    generate content - separate from the normal conversation history."""
    if ai_model.provider() == "claude":
        return ai_model.claude_once(prompt)
    if ai_model.provider() == "local":
        from openai import OpenAI
        client = OpenAI(base_url=LOCAL_LLM_BASE_URL, api_key="local", timeout=90.0, max_retries=0)
        response = client.chat.completions.create(
            model=LOCAL_LLM_MODEL,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=1200,
        )
        return response.choices[0].message.content.strip()
    else:
        try:
            response = ai_model.gemini_client().models.generate_content(model=GEMINI_MODEL, contents=prompt)
        except Exception as error:
            raise ai_model.ActionError(ai_model.explain(error)) from error
        return response.text.strip()


def match_file_request(user_text: str):
    """Returns (file_type, description) if this message asks for a file, else None.
    Creates nothing."""
    match = TRIGGER_PATTERN.search(user_text)
    if not match:
        return None
    file_type = match.group(1).lower()
    file_type = {"word doc": "word document", "document": "word document", "ppt": "powerpoint",
                 "presentation": "powerpoint", "spreadsheet": "excel"}.get(file_type, file_type)
    return file_type, match.group(2).strip().rstrip(".")


def create_file(file_type: str, description: str):
    """Generates the content and saves the file. Returns (reply_text, file_path);
    file_path is None if it failed."""
    try:
        if file_type in CODE_EXTENSIONS:
            ext = CODE_EXTENSIONS[file_type]
            prompt = (f"Write {file_type} code/text for: {description}\n"
                      f"Return ONLY the code/content itself, no explanation, no markdown fences.")
            content = _call_llm_for_content(prompt)
            content = re.sub(r'^```\w*\n?|```$', '', content.strip())
            path = create_text_file(description[:40], content, extension=ext)

        elif file_type in ("word document", "word doc", "document"):
            prompt = (f"Write the full content for a short document about: {description}\n"
                      f"Return plain paragraphs separated by newlines, no markdown formatting.")
            content = _call_llm_for_content(prompt)
            path = create_word_doc(description[:40], content, title=description[:60])

        elif file_type in ("powerpoint", "ppt", "presentation"):
            prompt = (
                f"Create a 5-slide presentation outline about: {description}\n"
                f'Return ONLY valid JSON in this exact format, nothing else:\n'
                f'{{"title": "...", "subtitle": "...", "slides": '
                f'[{{"heading": "...", "bullets": ["...", "...", "..."]}}]}}'
            )
            raw = _call_llm_for_content(prompt)
            raw = re.sub(r'^```\w*\n?|```$', '', raw.strip())
            data = json.loads(raw)
            slides = data.get("slides", [])
            if slides:
                slides[0]["subtitle"] = data.get("subtitle", "")
            path = create_powerpoint(description[:40], data.get("title", description), slides)

        elif file_type in ("excel", "spreadsheet"):
            prompt = (
                f"Create sample spreadsheet data about: {description}\n"
                f'Return ONLY valid JSON: {{"headers": ["col1", "col2"], "rows": [["a","b"], ["c","d"]]}}'
            )
            raw = _call_llm_for_content(prompt)
            raw = re.sub(r'^```\w*\n?|```$', '', raw.strip())
            data = json.loads(raw)
            path = create_excel(description[:40], data.get("headers", []), data.get("rows", []))

        else:
            content = _call_llm_for_content(f"Write content about: {description}")
            path = create_text_file(description[:40], content)

        filename = path.split("/")[-1].split("\\")[-1]
        return f"Done! I created {filename} for you.", path

    except Exception as e:
        return f"I ran into an error creating that file: {e}", None
