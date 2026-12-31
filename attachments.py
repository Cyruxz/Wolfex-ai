"""
Wolfex Assistant - Attachments (files, folders, images)

What this does:
  * Keeps a list of "active" attachments you added with the paperclip in the UI.
  * Answers questions about them ("summarize this folder", "what does app.py do?").
  * Edits them: text/code, .docx, and images. The ORIGINAL is never touched - the
    result is saved as <name>_edited.<ext> in your Wolfex output folder, and that
    new file becomes the active attachment so you can keep refining it.

Read-only formats: .pdf, .pptx, .xlsx (Wolfex can read and answer about them).

Small local models have small context windows, so everything goes through token
budgets (env WOLFEX_LOCAL_FILE_TOKENS / WOLFEX_LOCAL_EDIT_TOKENS to change).
"""

import os
import re
import io
import json
import time
import shutil
import difflib
import itertools
import subprocess
import sys
import threading

try:
    from file_tools import OUTPUT_DIR
except Exception:  # pragma: no cover - only if file_tools can't import
    OUTPUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wolfex_outputs")
os.makedirs(OUTPUT_DIR, exist_ok=True)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "wolfex_uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

# ---------------------------------------------------------------- limits
MAX_FILES_PER_UPLOAD = 300
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_ACTIVE = 500

SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", "env", "dist",
             "build", ".idea", ".vscode", ".next", ".cache", "site-packages"}
SKIP_EXTS = {".pyc", ".pyo", ".dll", ".exe", ".so", ".dylib", ".class", ".o", ".bin",
             ".zip", ".7z", ".rar", ".iso", ".msi", ".lock"}

TEXT_EXTS = {".txt", ".md", ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".json",
             ".csv", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs", ".php", ".sql",
             ".xml", ".yml", ".yaml", ".ini", ".cfg", ".toml", ".sh", ".bat", ".ps1", ".log",
             ".rb", ".kt", ".swift", ".r", ".tex", ".env.example"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
DOC_EXTS = {".docx", ".pdf", ".pptx", ".xlsx"}

# "Open" in the UI only launches these - never scripts/executables/html.
SAFE_OPEN_EXTS = TEXT_EXTS - {".py", ".js", ".bat", ".ps1", ".sh", ".html", ".php", ".ts",
                              ".tsx", ".jsx", ".cs", ".java"} | IMAGE_EXTS | DOC_EXTS


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _use_local():
    try:
        import ai_model
        return ai_model.provider() == "local"
    except Exception:
        return True


def qa_budget():
    return _env_int("WOLFEX_LOCAL_FILE_TOKENS", 1800) if _use_local() else 30000


def edit_budget():
    return _env_int("WOLFEX_LOCAL_EDIT_TOKENS", 1400) if _use_local() else 6000


def est_tokens(text):
    return max(1, len(text) // 4)


# ---------------------------------------------------------------- registry
_lock = threading.RLock()
_active = []          # list of dicts
_ids = itertools.count(1)


def _kind(ext):
    if ext in IMAGE_EXTS:
        return "image"
    if ext in DOC_EXTS:
        return "doc"
    return "text"


def _entry(rel, path, origin="upload"):
    ext = os.path.splitext(path)[1].lower()
    return {"id": next(_ids), "name": rel, "path": path, "ext": ext, "kind": _kind(ext),
            "size": os.path.getsize(path), "origin": origin}


def public_view(e):
    return {"id": e["id"], "name": e["name"], "kind": e["kind"], "size": e["size"], "ext": e["ext"]}


def list_active():
    with _lock:
        return [public_view(e) for e in _active]


def has_active():
    with _lock:
        return bool(_active)


def remove(att_id):
    with _lock:
        before = len(_active)
        _active[:] = [e for e in _active if e["id"] != att_id]
        return len(_active) != before


def clear():
    with _lock:
        n = len(_active)
        _active.clear()
        return n


def _clean_rel(name):
    """Untrusted client path -> safe relative path ('' if unusable)."""
    parts = re.split(r"[\\/]+", str(name or ""))
    out = []
    for p in parts:
        p = p.strip().strip(".").strip()
        p = re.sub(r"[\x00-\x1f<>:\"|?*]", "_", p)
        if not p or p in (".", ".."):
            continue
        out.append(p[:120])
    return "/".join(out)


def save_uploads(items):
    """items: iterable of (relative_name, bytes). Returns {"added": [...], "skipped": [...]}"""
    added, skipped = [], []
    batch = time.strftime("%Y%m%d-%H%M%S") + f"-{next(_ids)}"
    root = os.path.join(UPLOAD_DIR, batch)
    count = 0
    for raw_name, data in items:
        rel = _clean_rel(raw_name)
        if not rel:
            skipped.append({"name": str(raw_name)[:80], "why": "invalid name"})
            continue
        parts = rel.split("/")
        ext = os.path.splitext(parts[-1])[1].lower()
        if any(p in SKIP_DIRS for p in parts[:-1]):
            skipped.append({"name": rel, "why": "junk folder"})
            continue
        if ext in SKIP_EXTS:
            skipped.append({"name": rel, "why": "unsupported type"})
            continue
        if len(data) > MAX_FILE_BYTES:
            skipped.append({"name": rel, "why": "over 25 MB"})
            continue
        if count >= MAX_FILES_PER_UPLOAD:
            skipped.append({"name": rel, "why": "too many files (max 300)"})
            continue
        with _lock:
            if len(_active) >= MAX_ACTIVE:
                skipped.append({"name": rel, "why": "too many attached"})
                continue
        dest = os.path.abspath(os.path.join(root, *parts))
        if not dest.startswith(os.path.abspath(root) + os.sep):
            skipped.append({"name": rel, "why": "bad path"})
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(data)
        with _lock:
            e = _entry(rel, dest)
            _active.append(e)
        added.append(public_view(e))
        count += 1
    return {"added": added, "skipped": skipped}


# ---------------------------------------------------------------- reading
def read_text(path):
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        return f.read()


def extract_text(e):
    """Best-effort text of an attachment ('' for images / unreadable)."""
    p, ext = e["path"], e["ext"]
    try:
        if e["kind"] == "text":
            return read_text(p)
        if ext == ".docx":
            from docx import Document
            return "\n".join(par.text for par in Document(p).paragraphs)
        if ext == ".pdf":
            from pypdf import PdfReader
            return "\n".join((pg.extract_text() or "") for pg in PdfReader(p).pages)
        if ext == ".pptx":
            from pptx import Presentation
            out = []
            for i, slide in enumerate(Presentation(p).slides, 1):
                out.append(f"--- slide {i} ---")
                for sh in slide.shapes:
                    if getattr(sh, "has_text_frame", False) and sh.text_frame.text.strip():
                        out.append(sh.text_frame.text)
            return "\n".join(out)
        if ext == ".xlsx":
            from openpyxl import load_workbook
            wb = load_workbook(p, read_only=True, data_only=True)
            out = []
            for ws in wb.worksheets:
                out.append(f"--- sheet {ws.title} ---")
                for row in ws.iter_rows(values_only=True):
                    out.append(", ".join("" if c is None else str(c) for c in row))
            return "\n".join(out)
    except Exception as ex:
        return f"[could not read {e['name']}: {ex}]"
    return ""


# ---------------------------------------------------------------- LLM
def _llm(system, user, max_tokens=600, images=None):
    """One-shot call to whichever brain is configured. Replaceable in tests."""
    import ai_model
    if ai_model.provider() == "claude":
        return ai_model.claude_once(user, system, images or [])
    if ai_model.provider() == "local":
        from config import LOCAL_LLM_BASE_URL, LOCAL_LLM_MODEL
        from openai import OpenAI
        client = OpenAI(base_url=LOCAL_LLM_BASE_URL, api_key="local", timeout=120.0, max_retries=0)
        r = client.chat.completions.create(
            model=LOCAL_LLM_MODEL, temperature=0.2, max_tokens=max_tokens,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        return (r.choices[0].message.content or "").strip()
    from config import GEMINI_MODEL
    from google.genai import types
    client = ai_model.gemini_client()
    parts = [types.Part(text=user)]
    for data, mime in (images or []):
        parts.append(types.Part.from_bytes(data=data, mime_type=mime))
    try:
        r = client.models.generate_content(
            model=GEMINI_MODEL, contents=[types.Content(role="user", parts=parts)],
            config=types.GenerateContentConfig(system_instruction=system,
                                               max_output_tokens=max_tokens, temperature=0.2))
    except Exception as error:
        raise ai_model.ActionError(ai_model.explain(error)) from error
    return (r.text or "").strip()


QA_SYSTEM = ("You are Wolfex, a personal assistant. Answer ONLY from the attached file contents "
             "given below. If the answer is not in them, say so. Be concise. Put code in "
             "```fences```.")


# ---------------------------------------------------------------- routing
_EDIT_VERBS = (r"edit|fix|change|modify|update|rewrite|rephrase|shorten|lengthen|expand|"
               r"improve|translate|correct|replace|remove|delete|add|insert|append|prepend|"
               r"refactor|rename|format|tidy|indent|capitalize|uppercase|lowercase|sort|"
               r"merge|split|swap|move|make|convert|resize|rotate|flip|crop|compress|blur|"
               r"sharpen|brighten|darken|grayscale|greyscale")
EDIT_RE = re.compile(rf"\b({_EDIT_VERBS})\b", re.I)
FILE_WORDS = re.compile(r"\b(file|files|folder|attachment|attachments|attached|image|images|photo|"
                        r"picture|pic|document|doc|docx|pdf|ppt|pptx|slides?|sheet|excel|code|"
                        r"script|paragraph|intro|introduction|heading|conclusion|function)\b", re.I)
CLEAR_RE = re.compile(r"\b(clear|remove|detach|forget|drop)\b.*\b(attachments?|attached|files?|folder)\b", re.I)
LIST_RE = re.compile(r"\b(what|which|list|show)\b.*\b(files?|attachments?|attached)\b", re.I)


def _mentions(text, e):
    low = text.lower()
    base = os.path.basename(e["name"]).lower()
    stem = os.path.splitext(base)[0]
    return base in low or (len(stem) >= 3 and re.search(rf"\b{re.escape(stem)}\b", low) is not None)


def _targets(text, edit):
    with _lock:
        files = list(_active)
    named = [e for e in files if _mentions(text, e)]
    if named:
        return named
    low = text.lower()
    if re.search(r"\b(image|photo|picture|pic)\b", low):
        imgs = [e for e in files if e["kind"] == "image"]
        if imgs:
            return imgs[-1:] if edit else imgs
    if re.search(r"\b(docx|word|document)\b", low):
        d = [e for e in files if e["ext"] == ".docx"]
        if d:
            return d[-1:] if edit else d
    if len(files) == 1:
        return files
    return [] if edit else files


def _fmt_size(n):
    return f"{n/1024:.0f} KB" if n < 1024 * 1024 else f"{n/1024/1024:.1f} MB"


def _result(reply, speech=None, files=None, changed=False):
    return {"handled": True, "reply": reply, "speech": speech or reply,
            "files": files or [], "changed": changed}


def handle_message(text):
    """Returns {"handled": False} if the message isn't about attachments."""
    if not has_active():
        return {"handled": False}
    low = text.lower()

    if CLEAR_RE.search(low):
        n = clear()
        return _result(f"Done - cleared {n} attachment(s).", changed=True)
    if LIST_RE.search(low) and "attach" in low:
        names = ", ".join(e["name"] for e in list_active()[:15])
        return _result(f"Attached right now: {names}.")

    with _lock:
        files = list(_active)
    refers = FILE_WORDS.search(low) or any(_mentions(text, e) for e in files)
    if not refers:
        return {"handled": False}

    is_edit = bool(EDIT_RE.search(low)) and not re.match(
        r"\s*(what|why|how|who|when|where|explain|summari[sz]e|tell|is|are|does|do|can you explain)\b", low)
    targets = _targets(text, is_edit)
    if is_edit:
        if not targets:
            return _result("Which file should I edit? Mention its name, e.g. 'fix the bug in app.py'.")
        return _do_edit(text, targets[0])
    return _do_qa(text, targets)


# ---------------------------------------------------------------- Q&A
def _do_qa(question, targets):
    budget = qa_budget()
    parts, used, notes, image_inputs = [], 0, [], []
    for e in targets:
        if e["kind"] == "image":
            if _use_local():
                notes.append(f"{e['name']} is an image - my local model can't see images "
                             "(Claude and Gemini can).")
                continue
            mime = "image/" + ("jpeg" if e["ext"] in (".jpg", ".jpeg") else e["ext"][1:])
            with open(e["path"], "rb") as f:
                image_inputs.append((f.read(), mime))
            parts.append(f"[image attached: {e['name']}]")
            continue
        body = extract_text(e)
        room = budget - used
        if room <= 100:
            notes.append(f"Skipped {e['name']} (out of context budget).")
            continue
        if est_tokens(body) > room:
            body = body[: room * 4]
            notes.append(f"{e['name']} was too long, so I only read the first part.")
        used += est_tokens(body)
        parts.append(f"=== {e['name']} ===\n{body}")
    if not parts:
        return _result(" ".join(notes) or "Nothing readable is attached.")
    try:
        answer = _llm(QA_SYSTEM, "\n\n".join(parts) + f"\n\nQuestion: {question}",
                      max_tokens=500, images=image_inputs)
    except Exception as ex:
        return _result(f"I couldn't reach my brain to read the file: {ex}")
    if notes:
        answer += "\n\n(" + " ".join(notes) + ")"
    return _result(answer)


# ---------------------------------------------------------------- editing
def _out_path(e):
    stem, ext = os.path.splitext(os.path.basename(e["name"]))
    stem = re.sub(r"_edited(_\d+)?$", "", stem)
    for n in itertools.count(1):
        name = f"{stem}_edited{ext}" if n == 1 else f"{stem}_edited_{n}{ext}"
        p = os.path.join(OUTPUT_DIR, name)
        if not os.path.exists(p):
            return name, p


def _register_output(name, path):
    with _lock:
        e = _entry(name, path, origin="output")
        _active.append(e)
    return e


def _strip_fence(s):
    s = s.strip()
    m = re.match(r"^```[\w+-]*\n(.*?)\n?```\s*$", s, re.S)
    return m.group(1) if m else s


def _card(e, name):
    return {"name": name, "kind": e["kind"], "size": e["size"], "ext": e["ext"],
            "url": f"/media/outputs/{name}", "id": e["id"]}


def _do_edit(instruction, target):
    if target["kind"] == "image":
        return _edit_image(instruction, target)
    if target["ext"] == ".docx":
        return _edit_docx(instruction, target)
    if target["kind"] == "text":
        return _edit_plain(instruction, target)
    return _result(f"I can read {target['ext']} files but can't edit them yet. "
                   "I can edit text/code, .docx and images.")


def _edit_plain(instruction, e):
    original = read_text(e["path"])
    if est_tokens(original) > edit_budget():
        return _result(f"{e['name']} is too big for me to rewrite safely in local mode "
                       f"(about {est_tokens(original)} tokens, limit {edit_budget()}). "
                       "Try a smaller file, or switch to cloud mode for big edits.")
    system = ("You edit files. Apply the instruction and output the COMPLETE updated file "
              "only, no explanation, no markdown fences. Keep everything unrelated unchanged.")
    try:
        out = _strip_fence(_llm(system, f"File: {e['name']}\n\n{original}\n\nInstruction: {instruction}",
                                max_tokens=min(4000, edit_budget() + 600)))
    except Exception as ex:
        return _result(f"I couldn't reach my brain to edit: {ex}")
    if not out.strip():
        return _result("The edit came back empty, so I left your file alone.")
    # Truncation guard: a rewrite far shorter than the original, when the instruction
    # didn't ask to cut things, usually means the model ran out of room.
    if len(original) > 400 and len(out) < len(original) * 0.5 and not re.search(
            r"shorten|remove|delete|trim|cut|summar", instruction, re.I):
        return _result("That edit looks cut off (the result was much shorter than the file), "
                       "so I did NOT save it. Your file is untouched - try a smaller file or a more specific change.")
    if out.strip() == original.strip():
        return _result("I didn't find anything to change - the file is the same.")
    name, path = _out_path(e)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(out if out.endswith("\n") or not original.endswith("\n") else out + "\n")
    new = _register_output(name, path)
    diff = "\n".join(list(difflib.unified_diff(original.splitlines(), out.splitlines(),
                                               "before", "after", lineterm="", n=1))[:60])
    reply = f"Edited. Saved as {name} (original untouched).\n\n```diff\n{diff}\n```"
    return _result(reply, speech=f"Done. I saved the edited version as {name}.",
                   files=[_card(new, name)], changed=True)


def _edit_docx(instruction, e):
    from docx import Document
    doc = Document(e["path"])
    paras = doc.paragraphs
    numbered = "\n".join(f"[{i}] {p.text}" for i, p in enumerate(paras) if p.text.strip())
    if est_tokens(numbered) > edit_budget():
        return _result("That document is too long for me to edit in local mode. "
                       "Try a shorter one or cloud mode.")
    system = ("You edit a Word document given as numbered paragraphs. Output ONLY the paragraphs "
              "that change, one per line, as '[n] new text'. To add a paragraph after n write "
              "'[new after n] text'. To delete write '[n] <<DELETE>>'. No other text.")
    try:
        out = _llm(system, f"{numbered}\n\nInstruction: {instruction}", max_tokens=1500)
    except Exception as ex:
        return _result(f"I couldn't reach my brain to edit: {ex}")
    changes = 0
    adds = []
    for line in _strip_fence(out).splitlines():
        m = re.match(r"\s*\[(\d+)\]\s*(.*)$", line)
        a = re.match(r"\s*\[new after (\d+)\]\s*(.*)$", line, re.I)
        if a and int(a.group(1)) < len(paras):
            adds.append((int(a.group(1)), a.group(2)))
        elif m and int(m.group(1)) < len(paras):
            i, new = int(m.group(1)), m.group(2)
            if new.strip() == "<<DELETE>>":
                paras[i]._element.getparent().remove(paras[i]._element)
            elif new != paras[i].text:
                runs = paras[i].runs
                if runs:
                    runs[0].text = new
                    for r in runs[1:]:
                        r.text = ""
                else:
                    paras[i].add_run(new)
            else:
                continue
            changes += 1
    for idx, txt in sorted(adds, reverse=True):
        anchor = paras[idx]
        newp = doc.add_paragraph(txt)
        anchor._element.addnext(newp._element)
        changes += 1
    if not changes:
        return _result("I couldn't find anything to change in that document.")
    name, path = _out_path(e)
    doc.save(path)
    new = _register_output(name, path)
    return _result(f"Edited {changes} paragraph(s). Saved as {name} (original untouched). "
                   "Note: bold/italic inside changed paragraphs may reset.",
                   speech=f"Done. I saved the edited document as {name}.",
                   files=[_card(new, name)], changed=True)


# ---------- images
def parse_image_ops(text):
    t = text.lower()
    ops = []
    m = re.search(r"(\d{2,5})\s*[x×]\s*(\d{2,5})", t)
    if m:
        ops.append(("resize_exact", int(m.group(1)), int(m.group(2))))
    else:
        m = re.search(r"(?:width|wide)\D{0,12}(\d{2,5})|(\d{2,5})\s*(?:px)?\s*wide", t)
        if m:
            ops.append(("resize_w", int(m.group(1) or m.group(2))))
        m = re.search(r"height\D{0,12}(\d{2,5})|(\d{2,5})\s*(?:px)?\s*(?:tall|high)", t)
        if m:
            ops.append(("resize_h", int(m.group(1) or m.group(2))))
        m = re.search(r"(?:half|50\s*%)", t)
        if m and re.search(r"resize|smaller|shrink|scale", t):
            ops.append(("scale", 0.5))
    if re.search(r"rotate|turn", t):
        m = re.search(r"(\d{1,3})\s*(?:deg|°)?", t[t.find("rotate"):] if "rotate" in t else t)
        ops.append(("rotate", int(m.group(1)) if m else 90, "left" in t or "counter" in t))
    if re.search(r"flip|mirror", t):
        ops.append(("flip_v" if re.search(r"vertical|upside", t) else "flip_h",))
    if re.search(r"gr[ae]y ?scale|black and white|black & white|b&w", t):
        ops.append(("gray",))
    if "blur" in t:
        ops.append(("blur",))
    if "sharpen" in t:
        ops.append(("sharpen",))
    if re.search(r"brighten|brighter|lighter", t):
        ops.append(("bright", 1.3))
    if re.search(r"darken|darker", t):
        ops.append(("bright", 0.7))
    if re.search(r"contrast", t):
        ops.append(("contrast", 1.3))
    if re.search(r"crop.*square|square.*crop", t):
        ops.append(("crop_square",))
    m = re.search(r"convert.*\b(png|jpg|jpeg|webp|bmp)\b|\bto (png|jpg|jpeg|webp|bmp)\b", t)
    fmt = None
    if m:
        fmt = (m.group(1) or m.group(2)).replace("jpeg", "jpg")
    if re.search(r"compress|reduce (the )?size|smaller file", t):
        ops.append(("compress",))
    return ops, fmt


def _edit_image(instruction, e):
    from PIL import Image, ImageFilter, ImageEnhance, ImageOps
    ops, fmt = parse_image_ops(instruction)
    if not ops and not fmt:
        return _result("I can do these image edits: resize (width/height/800x600), rotate, flip, "
                       "grayscale, blur, sharpen, brighten/darken, contrast, crop square, "
                       "convert (png/jpg/webp) and compress. I can't do creative edits like "
                       "removing objects or changing backgrounds.")
    try:
        im = ImageOps.exif_transpose(Image.open(e["path"]))
        im.load()
    except Exception as ex:
        return _result(f"I couldn't open that image: {ex}")
    compress = False
    for op in ops:
        k = op[0]
        if k == "resize_exact":
            im = im.resize((op[1], op[2]))
        elif k == "resize_w":
            im = im.resize((op[1], max(1, round(im.height * op[1] / im.width))))
        elif k == "resize_h":
            im = im.resize((max(1, round(im.width * op[1] / im.height)), op[1]))
        elif k == "scale":
            im = im.resize((max(1, int(im.width * op[1])), max(1, int(im.height * op[1]))))
        elif k == "rotate":
            im = im.rotate(op[1] if op[2] else -op[1], expand=True)
        elif k == "flip_h":
            im = ImageOps.mirror(im)
        elif k == "flip_v":
            im = ImageOps.flip(im)
        elif k == "gray":
            im = ImageOps.grayscale(im)
        elif k == "blur":
            im = im.convert("RGB").filter(ImageFilter.GaussianBlur(3))
        elif k == "sharpen":
            im = im.convert("RGB").filter(ImageFilter.SHARPEN)
        elif k == "bright":
            im = ImageEnhance.Brightness(im.convert("RGB")).enhance(op[1])
        elif k == "contrast":
            im = ImageEnhance.Contrast(im.convert("RGB")).enhance(op[1])
        elif k == "crop_square":
            s = min(im.size)
            l, t = (im.width - s) // 2, (im.height - s) // 2
            im = im.crop((l, t, l + s, t + s))
        elif k == "compress":
            compress = True
    ext = "." + fmt if fmt else (e["ext"] if e["ext"] != ".gif" else ".png")
    if compress and not fmt and ext in (".png", ".bmp"):
        ext = ".jpg"
    stem = re.sub(r"_edited(_\d+)?$", "", os.path.splitext(os.path.basename(e["name"]))[0])
    for n in itertools.count(1):
        name = f"{stem}_edited{ext}" if n == 1 else f"{stem}_edited_{n}{ext}"
        path = os.path.join(OUTPUT_DIR, name)
        if not os.path.exists(path):
            break
    save_kwargs = {}
    if ext in (".jpg", ".jpeg"):
        im = im.convert("RGB")
        save_kwargs = {"quality": 70 if compress else 92, "optimize": True}
    elif ext == ".webp":
        save_kwargs = {"quality": 70 if compress else 90}
    elif ext == ".png" and compress:
        save_kwargs = {"optimize": True}
    im.save(path, **save_kwargs)
    new = _register_output(name, path)
    return _result(f"Done. Saved as {name} ({im.width}x{im.height}, {_fmt_size(new['size'])}). "
                   "Original untouched.",
                   speech=f"Done. I saved the edited image as {name}.",
                   files=[_card(new, name)], changed=True)


# ---------------------------------------------------------------- open/reveal helpers
def resolve_media(area, rel):
    base = UPLOAD_DIR if area == "uploads" else OUTPUT_DIR if area == "outputs" else None
    if base is None:
        return None
    p = os.path.abspath(os.path.join(base, *[x for x in re.split(r"[\\/]+", rel) if x]))
    if not p.startswith(os.path.abspath(base) + os.sep) or not os.path.isfile(p):
        return None
    return p


def reveal_in_folder(path):
    try:
        if sys.platform.startswith("win"):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(path)])
        return True
    except OSError:
        return False


def open_output(path):
    if os.path.splitext(path)[1].lower() not in SAFE_OPEN_EXTS:
        return False
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # noqa
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True
    except OSError:
        return False
