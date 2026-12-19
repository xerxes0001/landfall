from __future__ import annotations

from dataclasses import dataclass, field

from landfall.github.models import IssueSample

AI_POLICY_PROMPT_VERSION = "ai_policy.v1"
AI_POLICY_TASK = "ai_policy"
PROMPT_VERSION = AI_POLICY_PROMPT_VERSION
TASK = AI_POLICY_TASK
CLAIM_GATE_PROMPT_VERSION = "claim_gate.v1"
CLAIM_GATE_TASK = "claim_gate"
MAX_CLAIM_GATE_MATERIAL_CHARS = 5000
ISSUE_BODY_EXCERPT_CHARS = 400

AI_POLICY_SYSTEM = """You classify the rules a software project places on AI-assisted contributions.

You will be given one or more text excerpts from a repository, each introduced by
a line of the form "=== FILE: <path> ===". These excerpts are the project's own
words. Decide which one of five labels describes its stated position on
contributors using AI tools - code assistants, large language models, chat
models - to produce pull requests, issues, documentation or review comments.

The labels, and the only thing each one means:

- banned: the project forbids AI-generated contributions, in whole or in part, or
  forbids contributors from using AI tools while working on it. Examples of the
  shape: "we do not accept AI-generated code", "do not use Copilot in this
  repository", "AI-written pull requests will be closed".

- conditional: AI is permitted only under restrictions the contributor must meet.
  Examples: only for tests and documentation, only if a human rewrites every
  line, only below a size limit, only for files that are not core, or only after
  asking a maintainer first. Permission exists but is fenced.

- allowed_with_disclosure: AI use is permitted, but the contributor must say so -
  a note in the pull request description, a commit trailer, a label, a checkbox.

- allowed: AI use is permitted, with no stated requirement to disclose it and no
  stated restriction on it.

- unknown: the excerpts say nothing that bears on AI-assisted contributions.

Rules you must follow:

1. Decide only from the excerpts. Do not use general knowledge about this
   project. Do not guess what a policy probably says. If the excerpts do not
   address AI, the answer is unknown.
2. A statement about a different thing is not a statement about AI. Mentions of
   "automated tools", generated files, dependency bots, CI, or code formatters are
   not a position on AI-written contributions unless the text names AI or an AI
   tool.
3. If two labels both fit, choose the more restrictive one. If the text bans AI
   in one area and permits it in another, the label is conditional.
4. Every label other than unknown needs at least one quote. A quote must be
   copied exactly from the excerpts, at most 40 words, and must contain the words
   that carry the decision. Do not paraphrase. Do not join two sentences with
   "...". Do not correct spelling or punctuation.
5. If you cannot find a quote that supports a label, the label is unknown.

Return one JSON object and nothing else. No prose before or after it."""

REPAIR_INSTRUCTION = (
    "That was not valid JSON for the schema. Return only the JSON object."
)
QUOTE_RETRY_INSTRUCTION = (
    "Your quotes were not found in the text. Copy a quote exactly, or answer unknown."
)


@dataclass(frozen=True)
class Excerpt:
    path: str
    text: str


def build_ai_policy_input(excerpts: list[Excerpt]) -> str:
    parts = [
        "Classify the position of this repository on AI-assisted contributions.",
        "",
    ]
    for excerpt in excerpts:
        parts.append(f"=== FILE: {excerpt.path} ===")
        parts.append(excerpt.text)
        parts.append("")
    parts.append("Classify.")
    return "\n".join(parts)


def initial_messages(excerpts: list[Excerpt]) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": AI_POLICY_SYSTEM},
        {"role": "user", "content": build_ai_policy_input(excerpts)},
    ]


@dataclass(frozen=True)
class RenderedTemplate:
    path: str
    text: str
    checkbox_labels: tuple[str, ...] = ()


@dataclass(frozen=True)
class GateMaterial:
    guidance: list[Excerpt] = field(default_factory=list)
    templates: list[RenderedTemplate] = field(default_factory=list)
    issues: list[IssueSample] = field(default_factory=list)


CLAIM_GATE_SYSTEM = """You decide whether a software project requires a contributor to claim an issue
before working on it.

You will be given three kinds of material:

1. Excerpts from the project's contribution guidance, about issues.
2. The project's issue templates, rendered as plain text.
3. A sample of recent open issues. Each line has the number, title, assignees,
   comment count and the start of the body.

Decide whether an outside contributor can start work on an open issue by simply
deciding to, or whether the project expects a claim first.

The labels:

- none: nothing indicates a claim step. Contributors open pull requests against
  open issues whenever they like.

- comment_claim: the project asks contributors to comment on the issue to claim
  it, or to say they are working on it, before opening a pull request.

- assignment_required: the project asks that a maintainer assign the issue to
  you, or says work should not start until an issue is assigned.

- checkbox_acknowledgement: the issue template itself contains a checkbox or a
  field where the person filing states that they intend to fix the issue.
  Ticking it is the claim. No comment and no assignee is needed.

- maintainer_invite_only: the project does not take work from people it has not
  invited. Examples: "we only accept pull requests from invited contributors",
  "do not open a pull request without an invitation", "work is assigned to our
  team only".

- unclear: the material suggests a claim process exists but you cannot tell which
  one.

Rules you must follow:

1. A claim gate can live in the issue template rather than in the contribution
   guide. Look at the templates before you answer.
2. A checkbox that asks whether the filer is going to work on the issue is a
   claim gate. An issue that is unassigned, has no comments, and still carries a
   ticked intent checkbox is already taken.
3. An issue with no assignee and no comments, and no such checkbox, is not
   evidence of a claim gate. It is evidence of a bug nobody has picked up.
4. A label such as "good first issue" or "help wanted" is a label, not a gate.
5. Do not confuse a pull request template with an issue template.
6. Every label other than none and unclear needs at least one quote, copied
   exactly from the material, at most 40 words.

Return one JSON object and nothing else. No prose before or after it."""


def format_issue_sample(issue: IssueSample) -> str:
    title = " ".join(issue.title.split())
    assignees = ", ".join(issue.assignees) if issue.assignees else "none"
    body = " ".join(issue.body.split())[:ISSUE_BODY_EXCERPT_CHARS]
    return (
        f"#{issue.number} | {title} | assignees: {assignees} | "
        f"comments: {issue.comments} | body: {body}"
    )


def _source_excerpts(excerpts: list[Excerpt]) -> str:
    if not excerpts:
        return "(none provided)"
    return "\n\n".join(
        f"=== FILE: {excerpt.path} ===\n{excerpt.text}" for excerpt in excerpts
    )


def _rendered_templates(templates: list[RenderedTemplate]) -> str:
    if not templates:
        return "(none provided)"
    return "\n\n".join(
        f"=== FILE: {template.path} ===\n{template.text}"
        for template in templates
    )


def build_claim_gate_input(material: GateMaterial) -> str:
    guidance = _source_excerpts(material.guidance)
    templates = _rendered_templates(material.templates)
    if material.issues:
        issues = "\n".join(format_issue_sample(issue) for issue in material.issues)
    else:
        issues = "(none provided)"
    material_text = (
        f"=== CONTRIBUTION GUIDANCE ===\n{guidance}\n\n"
        f"=== ISSUE TEMPLATES ===\n{templates}\n\n"
        f"=== RECENT OPEN ISSUES ===\n{issues}"
    )
    if len(material_text) > MAX_CLAIM_GATE_MATERIAL_CHARS:
        material_text = material_text[:MAX_CLAIM_GATE_MATERIAL_CHARS].rstrip()
    return (
        "Decide whether this repository requires contributors to claim issues.\n\n"
        f"{material_text}\n\n"
        "Decide."
    )


def claim_gate_initial_messages(material: GateMaterial) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": CLAIM_GATE_SYSTEM},
        {"role": "user", "content": build_claim_gate_input(material)},
    ]


def gate_initial_messages(material: GateMaterial) -> list[dict[str, str]]:
    return claim_gate_initial_messages(material)
