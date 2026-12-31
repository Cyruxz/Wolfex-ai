"""
Wolfex Assistant - GitHub connector
Shows your repositories, issues, pull requests and notifications. Creating an issue,
commenting and closing always wait for your approval. It never touches code, merges or
deletes anything.
"""

import re

import requests

import connectors
from actions import Action, ActionError
from connectors import Connector, SignIn

API = "https://api.github.com"
SHOWN = 5            # rows per list, because replies are also read aloud
LONGEST = 600        # characters shown of one description or comment


def _call(method, path, token=None, **options):
    """One GitHub request. Errors never contain the token."""
    token = token or connectors.secret("github")
    if not re.fullmatch(r"[A-Za-z0-9_\-.]+", token):
        raise ActionError("That doesn't look like a GitHub token.")
    try:
        response = requests.request(
            method, API + path, timeout=20, **options,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "wolfex-assistant"})
        data = response.json() if response.content else {}
    except (requests.RequestException, ValueError) as error:
        if method != "GET":
            raise ActionError("GitHub didn't answer, so I don't know if that went through. "
                              "Check on GitHub before trying again.") from None
        raise ActionError(f"I couldn't reach GitHub ({type(error).__name__}).") from None
    if response.ok:
        return data
    said = str(data.get("message", "")) if isinstance(data, dict) else ""
    if response.status_code == 401:
        raise ActionError("GitHub didn't accept the token. It may have expired or been removed. "
                          "Press CONNECTORS to sign in again.")
    if response.status_code == 429 or "rate limit" in said.lower():
        raise ActionError("GitHub says that's too many requests. Try again in a few minutes.")
    if response.status_code == 403:
        raise ActionError("Your GitHub token isn't allowed to do that.")
    if response.status_code in (404, 410):
        raise ActionError("GitHub can't find that, or your token isn't allowed to see it.")
    raise ActionError(f"GitHub refused that ({response.status_code}): {said[:200]}")


def _check_token(token):
    return _call("GET", "/user", token)["login"]


# ---------------------------------------------------------------- repositories

def _repos():
    return _call("GET", "/user/repos", params={"sort": "pushed", "per_page": 100})


def _squash(name):
    return re.sub(r"[\W_]+", "", name.lower())


FILLER = r"\b(?:all|any|every|of|in|on|my|the|mine|github|repos?|repository|repositories)\b"


def _find_repo(name):
    """The full owner/name for a name as people say it, such as "shop app". A small model
    may copy more than the name, such as "shop app repo la enna", so that works too."""
    name = re.sub(r"^https?://github\.com/", "", name.strip(), flags=re.I).strip("/")
    name = re.sub(r"\.git$", "", name)
    if re.fullmatch(r"[\w.-]+/[\w.-]+", name) and ".." not in name:
        return name
    repos = _repos()
    wanted = {_squash(name), _squash(re.sub(FILLER, " ", name, flags=re.I))}
    found = [r["full_name"] for r in repos if _squash(r["name"]) in wanted]
    if not found:
        words = re.findall(r"[^\W_]+", name.lower())
        runs = {"".join(words[i:j]) for i in range(len(words)) for j in range(i + 1, len(words) + 1)}
        inside = [r for r in repos if _squash(r["name"]) in runs]
        longest = max((len(r["name"]) for r in inside), default=0)
        found = [r["full_name"] for r in inside if len(r["name"]) == longest]
    if len(found) == 1:
        return found[0]
    if found:
        raise ActionError("Which one do you mean: " + ", ".join(found) + "?")
    some = ", ".join(r["name"] for r in repos[:SHOWN])
    raise ActionError(f"I can't see a repository called {name}."
                      + (f" Your latest ones are {some}." if some else ""))


def _with_repo(args):
    return {**args, "repo": _find_repo(args["repo"])}


def _with_repo_or_all(args):
    """For lists: "my repositories" means all of them, not one with that name."""
    if not _squash(re.sub(FILLER, " ", args.get("repo", ""), flags=re.I)):
        return {}
    return _with_repo(args)


def _with_item(args):
    """Looks the issue up first, so the approval shows its real title."""
    args = _with_repo(args)
    item = _call("GET", f"/repos/{args['repo']}/issues/{args['number']}")
    return {**args, "title": item["title"], "state": item["state"],
            "kind": "pull request" if "pull_request" in item else "issue"}


# ---------------------------------------------------------------- reading

def _shorten(text, longest=LONGEST):
    text = re.sub(r"<!--.*?-->", "", text or "", flags=re.S).strip()
    return text if len(text) <= longest else text[:longest].rstrip() + "..."


def _more(total):
    return f"\nThat's {SHOWN} of {total}." if total > SHOWN else ""


def _list_repos(args, context):
    repos = _repos()
    if not repos:
        return "Your GitHub token can't see any repositories."
    lines = []
    for repo in repos[:SHOWN]:
        context.add_link(repo["full_name"], repo["html_url"], "private" if repo["private"] else "public")
        about = f": {_shorten(repo['description'], 120)}" if repo.get("description") else ""
        lines.append(f"{repo['name']}{about}")
    total = f"{len(repos)}+" if len(repos) == 100 else len(repos)
    more = f"\nThat's {SHOWN} of {total}." if len(repos) > SHOWN else ""
    return "Your latest repositories:\n" + "\n".join(lines) + more


def _list_items(kind, plural):
    def run(args, context):
        repo = args.get("repo")
        where = f"repo:{repo}" if repo else "involves:@me archived:false"
        found = _call("GET", "/search/issues", params={
            "q": f"is:{kind} is:open {where}", "sort": "updated", "per_page": SHOWN})
        place = f"in {repo}" if repo else "that involve you"
        if not found["items"]:
            return f"There are no open {plural} {place}."
        lines = []
        for item in found["items"]:
            name = item["repository_url"].split("/repos/")[-1]
            context.add_link(item["title"], item["html_url"], f"{name} #{item['number']}")
            lines.append(f"#{item['number']} {item['title']}" + ("" if repo else f" ({name})"))
        return f"Open {plural} {place}:\n" + "\n".join(lines) + _more(found["total_count"])
    return run


def _show_item(args, context):
    path = f"/repos/{args['repo']}/issues/{args['number']}"
    item = _call("GET", path)
    kind = "Pull request" if "pull_request" in item else "Issue"
    context.add_link(item["title"], item["html_url"], f"{args['repo']} #{item['number']}")
    author = (item.get("user") or {}).get("login", "someone")
    text = [f"{kind} #{item['number']} in {args['repo']}, {item['state']}, by {author}: {item['title']}"]
    if item.get("body"):
        text.append(_shorten(item["body"]))
    count = item.get("comments", 0)
    if count:
        # Comments come oldest first, so the newest are on the last page.
        comments = _call("GET", path + "/comments", params={"per_page": 1, "page": count})
        for comment in comments:
            who = (comment.get("user") or {}).get("login", "someone")
            text.append(f"Latest comment (of {count}), by {who}: {_shorten(comment['body'])}")
    return "\n".join(text)


def _notifications(args, context):
    try:
        found = _call("GET", "/notifications", params={"per_page": 50})
    except ActionError as error:
        if "isn't allowed" in str(error):
            raise ActionError("GitHub only shows notifications to a classic token. Sign out under "
                              "CONNECTORS, then sign in with one that has the notifications scope.") from None
        raise
    if not found:
        return "You have no unread GitHub notifications."
    lines = []
    for note in found[:SHOWN]:
        subject, repo = note["subject"], note["repository"]
        number = re.search(r"/(issues|pulls)/(\d+)$", subject.get("url") or "")
        url = repo["html_url"]
        if number:
            url += f"/{'pull' if number[1] == 'pulls' else 'issues'}/{number[2]}"
        context.add_link(subject["title"], url, repo["full_name"])
        lines.append(f"{subject['title']} ({repo['name']}, {note['reason'].replace('_', ' ')})")
    total = "50+" if len(found) == 50 else len(found)
    return "Unread on GitHub:\n" + "\n".join(lines) + (f"\nThat's {SHOWN} of {total}." if len(found) > SHOWN else "")


# ---------------------------------------------------------------- changing, always approved first

def _create_issue(args, context):
    item = _call("POST", f"/repos/{args['repo']}/issues",
                 json={"title": args["title"], "body": args.get("details", "")})
    context.add_link(item["title"], item["html_url"], f"{args['repo']} #{item['number']}")
    return f"Created issue #{item['number']} in {args['repo']}: {item['title']}"


def _comment(args, context):
    comment = _call("POST", f"/repos/{args['repo']}/issues/{args['number']}/comments",
                    json={"body": args["text"]})
    context.add_link(args["title"], comment["html_url"], f"{args['repo']} #{args['number']}")
    return f"Commented on #{args['number']} in {args['repo']}."


def _close(args, context):
    if args["state"] == "closed":
        return f"#{args['number']} in {args['repo']} was already closed."
    _call("PATCH", f"/repos/{args['repo']}/issues/{args['number']}", json={"state": "closed"})
    return f"Closed {args['kind']} #{args['number']} in {args['repo']}: {args['title']}"


def _match(user_text):
    """Clear phrases that don't need the AI."""
    text = re.sub(r"[^\w\s]", "", user_text.lower()).strip()
    asked = re.fullmatch(r"(?:(?:show|list|check|see|get|open)(?: me)? )?(?:my )?(?:open )?github "
                         r"(repos|repositories|issues|prs|pull requests|notifications)", text)
    if not asked:
        return None
    return {"repos": "github_repos", "repositories": "github_repos", "issues": "github_issues",
            "prs": "github_pull_requests", "pull requests": "github_pull_requests",
            "notifications": "github_notifications"}[asked[1]], {}


# ---------------------------------------------------------------- the connector

_REPO = {"type": "string", "description": "Repository name, as the user said it"}
_NUMBER = {"type": "integer", "description": "Issue or pull request number"}

CONNECTOR = Connector(
    id="github",
    name="GitHub",
    description="See your repositories, issues, pull requests and notifications, "
                "and create, comment on or close issues.",
    actions=(
        Action("github_repos", "List the user's GitHub repositories.", _list_repos, outside=True),
        Action("github_issues", "List open GitHub issues, in one repository or all of them.",
               _list_items("issue", "issues"), {"repo": _REPO}, optional=("repo",),
               prepare=_with_repo_or_all, outside=True),
        Action("github_pull_requests", "List open GitHub pull requests (PRs), in one repository or all of them.",
               _list_items("pr", "pull requests"), {"repo": _REPO}, optional=("repo",),
               prepare=_with_repo_or_all, outside=True),
        Action("github_read", "Read one GitHub issue or pull request by its number.", _show_item,
               {"repo": _REPO, "number": _NUMBER}, prepare=_with_repo, outside=True),
        Action("github_notifications", "Show the user's unread GitHub notifications.",
               _notifications, outside=True),
        Action("github_create_issue", "Create a new GitHub issue.", _create_issue,
               {"repo": _REPO, "title": {"type": "string", "description": "Short title"},
                "details": {"type": "string", "description": "More details, only if the user gave any"}},
               optional=("details",), risky=True, prepare=_with_repo,
               summary=lambda a: f"Create a GitHub issue in {a['repo']}: \"{a['title']}\""
                                 + (f" with the details \"{a['details']}\"" if a.get("details") else "")),
        Action("github_comment", "Write a comment on a GitHub issue or pull request.", _comment,
               {"repo": _REPO, "number": _NUMBER,
                "text": {"type": "string", "description": "The comment, in the user's words"}},
               risky=True, prepare=_with_item,
               summary=lambda a: f"Comment on {a['kind']} #{a['number']} \"{a['title']}\" in {a['repo']}, "
                                 f"as you: \"{a['text']}\""),
        Action("github_close", "Close a GitHub issue or pull request.", _close,
               {"repo": _REPO, "number": _NUMBER}, risky=True, prepare=_with_item,
               summary=lambda a: f"Close {a['kind']} #{a['number']} \"{a['title']}\" in {a['repo']}"),
    ),
    examples='"any open issues in my shop-app repo?" -> github_issues(repo=shop-app)\n'
             '"what does issue 12 in shop-app say?" -> github_read(repo=shop-app, number=12)',
    sign_in=SignIn(
        label="GitHub token",
        help="Create a token on GitHub, then paste it here. Under Repository access, pick the "
             "repositories Wolfex may see. The page already asks for issues and pull requests only, "
             "for 90 days. GitHub shows notifications only to a classic token, which can do much more.",
        url="https://github.com/settings/personal-access-tokens/new?name=Wolfex"
            "&description=Wolfex+on+my+PC&expires_in=90&issues=write&pull_requests=write",
        check=_check_token),
    match=_match)
