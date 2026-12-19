"""Skill pack: AMD SKILL.md format, keyword routing, catalog, context assembly.

Metadata beyond the AMD schema: ``Keywords`` / ``Route weight`` / ``Parses`` decide
routing, ``Core`` keeps a skill in every prompt, ``Enabled: false`` skips it, and
``Reference`` lists its skeleton files.  There is no stage gating: a skill is used
because its trigger fired, not because the pipeline reached a stage.  ``Evidence``
sections are skipped in prompts: they exist for the reader, not for the model.

Routing is size-aware: a ``Core`` skill is always loaded, and the rest are taken in
score order while the assembled context stays under ``max_chars`` (51200).  The top-ranked
match is never dropped for size, so the budget can only remove the second and later
skills -- the ones least likely to change the design.
"""

from __future__ import annotations

import os
import re

SKIP = ("evidence", "skill metadata")
SECTION = re.compile(r"^##\s+(.+?)\s*$", re.M)

#: Per-skill render budget (truncate past it); ``size`` measures against it.
REF_BUDGET = 15000
#: Default cap on the whole skill context (catalog + bodies), used by ``route``.
CONTEXT_CHARS = 51200
#: Skills with `**Enabled:** false` are not loaded; their names land here for tracing/review.
DISABLED: list[str] = []
#: Rendered context cache: the same stage asks for the same text 4-7 times per task.
_CONTEXT_CACHE: dict[tuple, str] = {}
_DISABLED_VALUES = ("false", "no", "off", "0")


class Skill:
    """A SKILL.md plus the metadata that decides when the code loads it.

    ``Core`` / ``Parses`` / ``Keywords`` / ``Route weight`` are declared in the
    skill itself, so the orchestration never hard-codes a skill name.
    """

    def __init__(self, name: str, description: str, trigger: str, signatures: list[str],
                 preamble: str, sections: list[tuple[str, str]], path: str,
                 core: bool = False, parses: list[str] | None = None,
                 keywords: list[str] | None = None, weight: int = 10,
                 refs: list[str] | None = None):
        self.name = name
        self.description = description
        self.trigger = trigger
        self.signatures = signatures
        self.preamble = preamble
        self.sections = sections
        self.path = path
        self.core = core
        self.parses = parses or []
        self.keywords = keywords or []
        self.weight = weight
        self.refs = refs or []        # files under reference/, injected with the body

    @property
    def section_names(self) -> list[str]:
        return [t for t, _ in self.sections]

    def render(self, sections: list[str] | None = None,
               budget: int = REF_BUDGET, include_refs: bool = True,
               skip: list[str] | None = None,
               drop_lines: set[str] | None = None) -> tuple[str, list[str], list[str]]:
        """``skip`` drops sections already sent, ``drop_lines`` drops repeated bullets."""
        if sections:
            wanted = [s.strip().lower() for s in sections if s and s.strip()]
            chosen = [(t, b) for t, b in self.sections
                      if any(t.lower().startswith(w) for w in wanted)] or self._default()
        else:
            chosen = self._default()
        if skip:
            low = {s.strip().lower() for s in skip}
            chosen = [(t, b) for t, b in chosen if t.lower() not in low]
        if drop_lines:
            kept = []
            for t, b in chosen:
                body = b
                if t.lower().startswith(("behavioral", "output")):
                    body = "\n".join(l for l in b.splitlines() if l.strip() not in drop_lines)
                kept.append((t, body))
            chosen = kept
        loaded = [t for t, _ in chosen]
        omitted = [t for t in self.section_names if t not in loaded and t.lower() not in
                   {s.strip().lower() for s in (skip or [])}]
        head = '<skill name="%s">\n%s\n' % (self.name, self.preamble)
        text = (head + "\n\n".join("## %s\n\n%s" % (t, b) for t, b in chosen)).rstrip()
        if omitted:
            text += "\n\n[not loaded in this stage: %s]" % ", ".join(omitted)
        for ref in (self.refs if include_refs else []):
            body, err = _read_ref(self.path, ref)
            if body:
                # A reference is injected whole or not at all.  Half a skeleton is
                # worse than a pointer: the model cannot see that it is cut off and
                # will copy a truncated list of states.  The pointer keeps it in the
                # catalog so the caller can load it deliberately.
                body = body.strip()
                if len(text) + len(body) + 64 <= budget:
                    text += "\n\n## reference/%s\n\n%s" % (ref, body)
                else:
                    text += ("\n\n[reference `%s` not injected here (%d bytes): "
                             "load it explicitly when needed, do not recite it from memory]\n"
                             % (ref, len(body)))
            elif err:
                text += "\n\n[reference %s could not be read: %s]" % (ref, err)
        if len(text) > budget:
            text = text[:budget] + "\n... [skill truncated]"
        return text + "\n</skill>", loaded, omitted

    def _default(self) -> list[tuple[str, str]]:
        return [(t, b) for t, b in self.sections
                if not any(t.lower().startswith(s) for s in SKIP)]


def load_skills(skill_dir: str) -> list[Skill]:
    skills = []
    DISABLED.clear()
    _CONTEXT_CACHE.clear()
    if not os.path.isdir(skill_dir):
        return skills
    for entry in sorted(os.listdir(skill_dir)):
        path = os.path.join(skill_dir, entry, "SKILL.md")
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                raw = fh.read()
        except OSError:
            continue
        meta, body = _front_matter(raw)
        preamble, sections = _sections(body)
        if _bullet(body, "Enabled").strip().strip("`").lower() in _DISABLED_VALUES:
            DISABLED.append(meta.get("name", entry))
            continue
        skills.append(Skill(meta.get("name", entry), meta.get("description", ""),
                            _bullet(body, "Trigger"),
                            re.findall(r"`([^`]+)`", _bullet(body, "Log signatures")),
                            preamble, sections, path,
                            core=_bullet(body, "Core").strip().strip("`").lower()
                            in ("true", "yes", "1"),
                            parses=_list(body, "Parses"),
                            keywords=_list(body, "Keywords"),
                            weight=_int(body, "Route weight"),
                            refs=_refs(body)))
    return skills


def find(skills: list[Skill], name: str) -> Skill | None:
    key = (name or "").strip().lower()
    return next((s for s in skills if s.name.lower() == key), None)


# ------------------------------------------------------------- selection


def route(skills: list[Skill], prompt: str, parsed: set | None = None,
          limit: int = 4, max_chars: int | None = CONTEXT_CHARS) -> list[Skill]:
    """Core skills always apply; the rest are ranked by parser hit, then keywords.

    ``max_chars`` caps the assembled context (catalog + bodies).  The best-scoring
    non-Core match is always admitted; later ones are admitted only while they fit,
    so a large skill cannot evict the class-specific one or crowd out everything else.
    """
    text = re.sub(r"\s+", " ", (prompt or "").lower())
    kinds = set(parsed or ())
    scored: dict[str, int] = {}
    for skill in skills:
        if skill.core:
            continue
        if kinds & set(skill.parses):
            scored[skill.name] = 100
        elif any(_hit(text, k) for k in skill.keywords):
            scored[skill.name] = skill.weight
    ordered = sorted(scored.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    core = [s for s in skills if s.core]
    extra = [s for s in (find(skills, n) for n, _ in ordered) if s]
    if max_chars is None:
        return core + extra
    used = sum(size(s) for s in core) + len(catalog(skills)) + 2
    # Trim from the tail only: the best match is never dropped for size, and the
    # marginal ones go in score order until the context fits.
    while len(extra) > 1 and used + sum(size(s) + 1 for s in extra) > max_chars:
        extra.pop()
    return core + extra


def select(skills: list[Skill], prompt: str, kinds: set | None = None,
           llm_names: list[str] | None = None) -> list[str]:
    """Merge the keyword route with the LLM's pick into one ordered skill list.

    Priority tiers (higher first):
      1. parser-hit skills - they come from a table/waveform/state table printed in the
         prompt, so they are mandatory;
      2. skills named by *both* the keyword route and the LLM;
      3. everything else, ordered by Skill.weight and then by keyword-hit count
         (this tier also holds skills only the LLM asked for).
    Core skills always lead the list.  The caller trims the tail to the context budget.
    """
    text = re.sub(r"\s+", " ", prompt or "")
    kinds = set(kinds or ())
    kw_hits: dict[str, int] = {}
    for skill in skills:
        if skill.core:
            continue
        kw_hits[skill.name] = sum(1 for k in skill.keywords if _hit(text, k))
    llm_set = {n.strip().lower() for n in (llm_names or []) if n.strip()}

    def tier(skill: Skill) -> int:
        if kinds & set(skill.parses):
            return 0
        keyword = kw_hits.get(skill.name, 0) > 0
        named = skill.name.lower() in llm_set
        if keyword and named:
            return 1
        if keyword or named:
            return 2
        return -1

    ranked = []
    for skill in skills:
        if skill.core:
            continue
        t = tier(skill)
        if t < 0:
            continue
        ranked.append((t, -skill.weight, -kw_hits.get(skill.name, 0), skill.name, skill))
    ranked.sort(key=lambda r: r[:4])
    core = [s.name for s in skills if s.core]
    if len(ranked) < 2:
        return core + [r[4].name for r in ranked]
    # 头尾效应：契约型的 Core 放头部；**最贴近本题**的那条放尾部，紧贴题面，相当于
    # 动手前的最后一条指令；其余作为参考性内容留在中段。
    # 判定顺序：模型只点名了一条 → 就是它；否则 parse 命中 > 双路重叠 > 权重。
    by_name = {r[4].name: r for r in ranked}
    tail = None
    if len(llm_names or []) == 1 and (llm_names[0] in by_name):
        tail = by_name[llm_names[0]]
    if tail is None:
        tail = min(ranked, key=lambda r: (r[0], r[1], r[3]))
    rest = [r[4].name for r in ranked if r is not tail]
    return core + rest + [tail[4].name]


def load_skill(skills: list[Skill], names: list[str] | None, loader: str = "workflow"
               ) -> tuple[list[str], list[str]]:
    """两个 loader 唯一的落地实现：把请求的技能名规范化。

    ``loader`` 只用于区分来源（`workflow` = 控制流按 parse/关键词，`llm` = 模型调用
    `load_skill` 工具），落地逻辑完全一致：忽略未知名字、去掉 Core（Core 恒在）、
    保序去重。返回 ``(规范名列表, 未识别的名字)``。
    """
    if loader not in ("workflow", "llm"):
        loader = "workflow"
    kept: list[str] = []
    unknown: list[str] = []
    for raw in (names or []):
        name = str(raw or "").strip()
        if not name:
            continue
        skill = find(skills, name) or find(skills, "rtl-" + name) or \
            next((s for s in skills if s.name.lower().endswith(name.lower())), None)
        if skill is None:
            unknown.append(name)
            continue
        if skill.core:
            continue
        if skill.name not in kept:
            kept.append(skill.name)
    return kept, unknown


def trim(skills: list[Skill], names: list[str], max_chars: int | None = None) -> list[str]:
    """Cut the merged list down to the context budget, keeping the priority order.

    Core skills are always kept; the first non-Core skill is always kept (it is the
    best match); the rest are admitted in order while the assembled context fits.
    """
    max_chars = CONTEXT_CHARS if max_chars is None else max_chars
    core = [n for n in names if (find(skills, n) and find(skills, n).core)]
    rest = [n for n in names if n not in core]
    # `select()` 把最重要的一条放在末尾（紧贴题面）：裁剪只能动中段，不能动头尾。
    tail = rest[-1:] if rest else []
    middle = rest[:-1]
    used = sum(size(find(skills, n)) for n in core if find(skills, n)) + len(catalog(skills)) + 2
    used += sum(size(find(skills, n)) for n in tail if find(skills, n))
    kept: list[str] = []
    for n in middle:
        skill = find(skills, n)
        if not skill:
            continue
        if used + size(skill) > max_chars:
            break
        kept.append(n)
        used += size(skill) + 1
    return core + kept + tail


def size(skill: Skill) -> int:
    """Rendered length of one skill, cached: routing needs it for the budget."""
    cached = getattr(skill, "_size", None)
    if cached is None:
        cached = len(skill.render()[0])
        skill._size = cached
    return cached


def _hit(text: str, keyword: str) -> bool:
    """Whole-word hit, case-insensitive; a trailing `*` turns it into a prefix hit.

    `pos` matches only the standalone word `pos` (so `position` does not count),
    while `minterm*` matches `minterm`, `minterms`, `minterm-of-...` but still
    respects the word boundary on both sides.
    """
    kw = (keyword or "").strip().lower()
    if not kw:
        return False
    prefix = kw.endswith("*")
    if prefix:
        kw = kw[:-1]
    if not kw:
        return False
    head = r"(?<![a-z0-9_])" if kw[0].isalnum() else ""
    tail = r"[a-z0-9_]*" if prefix else (r"(?![a-z0-9_])" if kw[-1].isalnum() else "")
    return re.search(head + re.escape(kw) + tail, text.lower()) is not None


def catalog(skills: list[Skill]) -> str:
    """One line per skill: enough for any agent to know what exists."""
    lines = ["## Skill catalog (judge applicability by Trigger; bodies are given when routed)", ""]
    for s in skills:
        tag = "Core" if s.core else "route"
        refs = " (refs: %s)" % ", ".join(s.refs) if s.refs else ""
        line = "- **%s** [%s] — %s%s" % (s.name, tag, s.trigger or s.description, refs)
        lines.append(line.rstrip("；; "))
    return "\n".join(lines)


def context(skills: list[Skill], names: list[str] | None = None,
            budget: int = REF_BUDGET, lazy: bool = False) -> str:
    """Catalog of the whole pack plus the bodies of the routed skills.

    Identical content is sent once: a section byte-identical to one already sent
    (typically `Output Format`) is skipped whole, and duplicate `Behavioral Constraints`
    bullets are skipped line by line. The skill files are untouched, so `load_skill`
    still returns a self-contained body.
    """
    names = list(names or [])
    key = (tuple(s.name for s in skills), tuple(names), bool(lazy), int(budget))
    hit = _CONTEXT_CACHE.get(key)
    if hit is not None:
        return hit
    picked = [find(skills, n) for n in names]
    picked = [s for s in picked if s]
    parts = [catalog(skills)]
    seen_section: dict[str, str] = {}
    seen_lines: set[str] = set()
    for skill in picked:
        default = skill._default()
        skip = [t for t, b in default if seen_section.get(t.lower()) == b]
        text = skill.render(budget=budget, include_refs=not lazy,
                            skip=skip, drop_lines=seen_lines)[0]
        for t, b in default:
            seen_section.setdefault(t.lower(), b)
            if t.lower().startswith("behavioral"):
                seen_lines |= {l.strip() for l in b.splitlines() if l.startswith("- ")}
        parts.append(text)
    out = "\n\n".join(p for p in parts if p)
    _CONTEXT_CACHE[key] = out
    return out


# -------------------------------------------------------------------- parsing

def _front_matter(raw: str) -> tuple[dict, str]:
    if not raw.lstrip().startswith("---"):
        return {}, raw.strip()
    m = re.match(r"^\s*---\s*\n(.*?)\n---\s*\n?(.*)$", raw, re.S)
    if not m:
        return {}, raw.strip()
    head, body = m.group(1), m.group(2)
    meta, key, block = {}, None, []
    for line in head.splitlines():
        if line[:1] in (" ", "\t") and key:
            block.append(line.strip())
            continue
        if key and block:
            meta[key] = " ".join(block)
        key, block = None, []
        if ":" in line:
            k, _, v = line.partition(":")
            v = v.strip()
            if v in ("|", ">", "|-", ">-", ""):
                key = k.strip()
            else:
                meta[k.strip()] = v.strip("\"'")
    if key and block:
        meta[key] = " ".join(block)
    return meta, body.strip()


def _sections(body: str) -> tuple[str, list[tuple[str, str]]]:
    body = re.sub(r"<!--.*?-->", "", body, flags=re.S).strip()
    hits = list(SECTION.finditer(body))
    if not hits:
        return body.strip(), []
    sections = [(m.group(1), body[m.end():hits[i + 1].start() if i + 1 < len(hits) else len(body)].strip())
                for i, m in enumerate(hits)]
    return body[:hits[0].start()].strip(), sections


def _list(body: str, label: str) -> list[str]:
    """Comma-separated, backticks optional: ``a, `b` `` -> [a, b]."""
    raw = _bullet(body, label)
    return [x.strip().strip("`").lower() for x in raw.split(",") if x.strip()]


def _refs(body: str) -> list[str]:
    """`reference/a.md`, `b.md` -> ["a.md", "b.md"] (comma separated, prefix optional)."""
    raw = _bullet(body, "Reference")
    out = []
    for item in raw.split(","):
        item = item.strip().strip("`").strip()
        if item:
            out.append(item.split("/")[-1] if item.startswith("reference/") else item)
    return out


def _read_ref(skill_path: str, name: str) -> tuple[str, str]:
    base = os.path.join(os.path.dirname(skill_path), "reference")
    safe = os.path.basename((name or "").strip())
    path = os.path.join(base, safe)
    if not safe or not os.path.isfile(path):
        return "", "not found: %s" % (safe or "(empty)")
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read(), ""
    except OSError as exc:
        return "", str(exc)


def _int(body: str, label: str, default: int = 10) -> int:
    raw = _bullet(body, label)
    return int(raw) if raw.strip().isdigit() else default


def _bullet(body: str, label: str) -> str:
    m = re.search(r"^\s*[-*]\s*\*\*%s:?\*\*\s*(.+)$" % re.escape(label),
                  body, re.M | re.I)
    return m.group(1).strip() if m else ""

# ------------------------------------------------------------ tool schema and dispatch
