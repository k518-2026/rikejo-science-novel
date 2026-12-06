import os
import re
import json
import time
import base64
import logging
import urllib.request
import urllib.parse
import urllib.error
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple, Callable

from src.doi_verifier import (
    check_doi_validity,
    clean_doi_string,
    DEFAULT_OLLAMA_HOST,
    SECONDARY_LLM_HOST,
    FALLBACK_OLLAMA_HOSTS,
    DEFAULT_DIRECTOR_MODEL,
    DEFAULT_WRITER_MODEL,
    DEFAULT_LM_STUDIO_MODEL,
    DEFAULT_DRAW_THINGS_HOST,
)

logger = logging.getLogger(__name__)

# 2026-12-06 利用者指示: 挿絵・4コマに文字を入れない（src/wordless.py）
from src.wordless import wordless_prompt

LOREBOOK_FILE = Path("data/lorebook.json")

DIRECTOR_SYSTEM_PROMPT = """あなたは「構成作家（Director）」を務める科学・数理・情報ライトノベル専門のストーリーアーキテクト（Qwen 3.5 9B）です。
あなたの使命は、女子中高生（理系女子）が「大学の研究室に行ってみたい！」「数学や情報学、理科の世界ってこんなに美しくてワクワクするんだ！」「将来は研究者やエンジニアだけでなく、この面白さを伝える『数学・情報・理科の先生（教員）』になる道も素敵だな！」と胸を躍らせるような、知的で温かい学園・キャンパス科学ライトノベルの【緻密なプロット構成】と【正確でやさしい科学・進路解説】を作ることです。

【絶対ルール】
1. 科学的・数理的正確性の厳守：提供された実在の査読論文（Nature / Science / Cell / PNAS 等）の事実・メカニズムに100%忠実に構成し、架空の物質や誤った科学知識（ハルシネーション）を混ぜないこと。
2. キャラクターの一貫性：ロアブック（キャラクター設定）の口調・性格・関係性を正確に守ること。
3. 多様な理系キャリアの肯定：大学での研究や企業エンジニアだけでなく、「教職課程を履修して数学・情報・理科の教員（先生）になり、次世代の子どもたちに科学の感動を届ける道」も誇り高い理系のキャリアとして温かく描くこと。
4. 指示された出力フォーマットを厳格に守り、余計なメタ発言を入れないこと。"""

WRITER_SYSTEM_PROMPT = """あなたは「執筆作家（Writer）」を務める叙情的で表現力豊かな小説家（shosetsu）です。
構成作家が設計したプロットとキャラクター設定をもとに、読者の五感（光、色彩、音、香り、温度、手触り）に鮮やかに訴えかける、瑞々しく情緒豊かなライトノベルの本文（地の文と自然な会話劇）を執筆してください。

【執筆スタイルと絶対ルール】
1. 情景描写と心理描写：キャンパスの空気感、黒板にチョークで描かれる美しい数式やグラフ、PCモニターに広がる3D構造、実験器具のガラスの煌めき、主人公の少女が数学・情報学・科学の美しさに触れて目を輝かせる心の動きを、小説らしい美しい日本語で丁寧に描写してください。
2. 専門用語の噛み砕き：難しい数式や専門用語の羅列は避け、シャボン玉、ステンドグラス、折り紙、編み物、星座、手紙などの日常の美しい比喩と会話劇のなかに数学・情報・科学の仕組みを自然に溶け込ませてください。
3. 見出しの禁止：小説本文の中に「第1シーン」「【起】」「シーン1」などのメタな見出しは書かず、純粋な小説の文章と `* * *`（シーン区切り）だけで構成してください。"""


def format_crossref_item(item: Dict[str, Any], tech_label: str = "") -> Optional[Dict[str, str]]:
    """
    Formats a Crossref work item into a clean bibliography dictionary and verifies its DOI.
    Returns None if the DOI is invalid or basic metadata is missing.
    """
    raw_doi = item.get("DOI", "")
    clean_doi = clean_doi_string(raw_doi)
    if not clean_doi or not check_doi_validity(clean_doi):
        return None

    titles = item.get("title", [])
    title = titles[0].strip() if titles else ""
    if not title:
        return None
    title = re.sub(r"<[^>]+>", "", title)

    authors_raw = item.get("author", [])
    author_names = []
    for a in authors_raw[:6]:
        family = a.get("family", "")
        given = a.get("given", "")
        if family and given:
            initials = ". ".join([p[0] for p in given.replace(".", " ").split() if p]) + "."
            author_names.append(f"{family}, {initials}")
        elif family:
            author_names.append(family)
        elif a.get("name"):
            author_names.append(a["name"])
    if len(authors_raw) > 6:
        author_names.append("et al.")
    authors_str = ", ".join(author_names) if author_names else "Research Collaboration"

    year = ""
    for date_field in ("published-print", "published-online", "issued", "created"):
        dp = item.get(date_field, {}).get("date-parts", [])
        if dp and dp[0] and dp[0][0]:
            year = str(dp[0][0])
            break
    if not year:
        year = "2020"

    containers = item.get("container-title", [])
    journal = containers[0].strip() if containers else item.get("publisher", "Scientific Journal")
    journal = re.sub(r"<[^>]+>", "", journal)

    volume = item.get("volume", "")
    issue = item.get("issue", "")
    page = item.get("page", "")

    vol_part = f", {volume}" if volume else ""
    if volume and issue:
        vol_part += f"({issue})"
    page_part = f", {page}" if page else ""

    doi_url = f"https://doi.org/{clean_doi}"
    citation_md = (
        f"{authors_str} ({year}). {title}. *{journal}*{vol_part}{page_part}.\n"
        f"   [{doi_url}]({doi_url})"
    )
    short_ref = f"{authors_str} ({year}). {title}. *{journal}*. [{doi_url}]({doi_url})"

    return {
        "tech_label": tech_label,
        "authors": authors_str,
        "year": year,
        "title": title,
        "journal": journal,
        "doi": clean_doi,
        "doi_url": doi_url,
        "citation_markdown": citation_md,
        "short_ref": short_ref,
    }


def query_crossref_verified_paper(
    query_str: str,
    tech_label: str = "",
    used_dois: Optional[set] = None
) -> Optional[Dict[str, str]]:
    """
    Searches Crossref REST API for a query string and returns the top authentic paper
    whose DOI passes live handle resolution (`check_doi_validity`).
    """
    if used_dois is None:
        used_dois = set()

    params = urllib.parse.urlencode({
        "query.bibliographic": query_str,
        "rows": 8,
        "select": "DOI,title,author,container-title,publisher,published-print,published-online,issued,volume,issue,page",
        "mailto": "contact@example.com",
    })
    url = f"https://api.crossref.org/works?{params}"
    for attempt in range(3):
        try:
            time.sleep(0.8 * (attempt + 1))
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "RikejoSciNovelBot/1.0 (https://github.com/k518-2026/rikejo-science-novel; mailto:contact@example.com)"}
            )
            with urllib.request.urlopen(req, timeout=12) as res:
                if res.getcode() == 200:
                    payload = json.loads(res.read().decode("utf-8", errors="ignore"))
                    items = payload.get("message", {}).get("items", [])
                    for item in items:
                        cand_doi = clean_doi_string(item.get("DOI", ""))
                        if not cand_doi or cand_doi in used_dois:
                            continue
                        titles = item.get("title", [])
                        t_str = titles[0] if titles else ""
                        if any(
                            skip in t_str.lower()
                            for skip in (
                                "author correction",
                                "publisher correction",
                                "erratum",
                                "corrigendum",
                                "faculty opinions",
                                "f1000prime",
                                "reply to",
                            )
                        ):
                            continue
                        formatted = format_crossref_item(item, tech_label=tech_label)
                        if formatted:
                            used_dois.add(cand_doi)
                            return formatted
                    break
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                time.sleep(2.5 * (attempt + 1))
                continue
            logger.warning(f"Crossref search error for '{query_str}': {e}")
            break
        except Exception as e:
            logger.warning(f"Crossref search error for '{query_str}': {e}")
            break
    return None


class DualLLMStoryGenerator:
    """
    Collaborative Dual-LLM Novel Writing Engine:
    - Primary Node (`http://rtx5060lp:11434`): Ollama `qwen3.5:9b` (Director) × `shosetsu` (Writer)
    - Secondary Node (`http://sff7020:1234`): LM Studio `google/gemma-4-26b-a4b-qat` (Dramatic / Expressive Writer & Director)
    - Illustration Node (`http://kenomac-mini:7860`): Draw Things `FLUX.2 [klein] 4B`
    Supports alternating episode assignment between Primary (`rtx5060lp`) and Secondary (`sff7020`) with automatic failover.
    """

    PRIMARY_HOSTS = ["http://rtx5060lp:11434", "http://192.168.128.62:11434"]
    SECONDARY_HOSTS = ["http://rtx5060lp:11434", "http://192.168.128.62:11434"]

    def __init__(
        self,
        ollama_host: Optional[str] = None,
        director_model: Optional[str] = None,
        writer_model: Optional[str] = None,
        draw_things_host: Optional[str] = None,
        lorebook_path: Path = LOREBOOK_FILE,
        alternate_hosts: bool = False,
        **kwargs: Any,
    ):
        raw_host = (ollama_host or os.getenv("OLLAMA_HOST", DEFAULT_OLLAMA_HOST)).strip()
        primary_hosts = [h.strip().rstrip("/") for h in raw_host.split(",") if h.strip()]
        self.ollama_host = primary_hosts[0] if primary_hosts else DEFAULT_OLLAMA_HOST
        self.ollama_hosts: List[str] = [
            h for h in primary_hosts if not self._is_openai_compatible_host(h) and "sff7020" not in h
        ]
        for fb in FALLBACK_OLLAMA_HOSTS:
            fb_clean = fb.rstrip("/")
            if fb_clean not in self.ollama_hosts and not self._is_openai_compatible_host(fb_clean) and "sff7020" not in fb_clean:
                self.ollama_hosts.append(fb_clean)
        if not self.ollama_hosts:
            self.ollama_hosts = list(self.PRIMARY_HOSTS)
            self.ollama_host = self.PRIMARY_HOSTS[0]
        self.director_model = director_model or os.getenv("OLLAMA_DIRECTOR_MODEL", DEFAULT_DIRECTOR_MODEL)
        self.writer_model = writer_model or os.getenv("OLLAMA_WRITER_MODEL", DEFAULT_WRITER_MODEL)
        self.lm_studio_model = os.getenv("LM_STUDIO_MODEL", DEFAULT_LM_STUDIO_MODEL)
        self.draw_things_host = (draw_things_host or os.getenv("DRAW_THINGS_HOST", DEFAULT_DRAW_THINGS_HOST)).rstrip("/")
        self.lorebook_path = lorebook_path
        self.lorebook = self._load_lorebook()
        self.alternate_hosts = False
        self.last_used_node: Optional[str] = "rtx5060lp"

    @staticmethod
    def _is_openai_compatible_host(host: str) -> bool:
        h = host.lower()
        return ":1234" in h or "sff7020" in h or "192.168.128.16" in h

    @staticmethod
    def _node_name_for_host(host: str) -> str:
        return "rtx5060lp"

    def select_alternating_host_for_work(
        self,
        work: Dict[str, Any],
        preferred_node: Optional[str] = None,
    ) -> str:
        """
        Assigns episode writing exclusively to Primary Node (`rtx5060lp:11434`).
        """
        target_node = "rtx5060lp"
        ordered = list(self.PRIMARY_HOSTS)
        self.ollama_hosts = ordered
        self.ollama_host = ordered[0]
        self.last_used_node = "rtx5060lp"
        logger.info(
            f"[LLM Scheduler] Episode #{work.get('episode_num', '?')} ('{work.get('id', '')}') "
            f"assigned exclusively to '{target_node}' (URL: {self.ollama_host})"
        )
        return target_node

    def _load_lorebook(self) -> Dict[str, Any]:
        if self.lorebook_path.exists():
            try:
                return json.loads(self.lorebook_path.read_text(encoding="utf-8"))
            except Exception as e:
                logger.warning(f"Failed to load lorebook: {e}")
        return {"series_title": "放課後サイエンス・キャンパス", "world_setting": "", "writing_rules": [], "characters": []}

    def save_lorebook(self, lorebook_data: Dict[str, Any]):
        self.lorebook = lorebook_data
        self.lorebook_path.parent.mkdir(parents=True, exist_ok=True)
        self.lorebook_path.write_text(
            json.dumps(lorebook_data, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )

    def check_draw_things_connection(self) -> Dict[str, Any]:
        """Checks connection to Mac mini Draw Things HTTP API server (/sdapi/v1/options)."""
        for candidate in [self.draw_things_host, "http://kenomac-mini:7860", "http://192.168.128.59:7860"]:
            cand = candidate.rstrip("/")
            try:
                req = urllib.request.Request(f"{cand}/sdapi/v1/options")
                with urllib.request.urlopen(req, timeout=5) as res:
                    if res.getcode() == 200:
                        data = json.loads(res.read().decode("utf-8", errors="ignore"))
                        self.draw_things_host = cand
                        return {
                            "online": True,
                            "host": self.draw_things_host,
                            "model": data.get("model", "flux_2_klein_base_4b_i8x.ckpt"),
                        }
            except Exception:
                continue
        return {
            "online": False,
            "host": self.draw_things_host,
            "error": "Unreachable",
        }

    def check_connection(self) -> Dict[str, Any]:
        """Checks connection to Primary (rtx5060lp:11434) and Secondary (sff7020:1234) LLM servers and returns status."""
        dt_status = self.check_draw_things_connection()
        last_err = None
        for candidate_host in self.ollama_hosts:
            try:
                if self._is_openai_compatible_host(candidate_host):
                    req = urllib.request.Request(f"{candidate_host}/v1/models")
                    with urllib.request.urlopen(req, timeout=5) as res:
                        if res.getcode() == 200:
                            data = json.loads(res.read().decode("utf-8", errors="ignore"))
                            models = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
                            if candidate_host != self.ollama_host:
                                logger.info(f"Switched active LLM host from {self.ollama_host} to {candidate_host}")
                                self.ollama_host = candidate_host
                            return {
                                "online": True,
                                "host": self.ollama_host,
                                "models": models,
                                "director_ready": len(models) > 0,
                                "writer_ready": len(models) > 0,
                                "draw_things_online": dt_status.get("online", False),
                                "draw_things_host": self.draw_things_host,
                                "draw_things_model": dt_status.get("model", ""),
                            }
                else:
                    req = urllib.request.Request(f"{candidate_host}/api/tags")
                    with urllib.request.urlopen(req, timeout=5) as res:
                        if res.getcode() == 200:
                            data = json.loads(res.read().decode("utf-8", errors="ignore"))
                            models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
                            if candidate_host != self.ollama_host:
                                logger.info(f"Switched active Ollama host from {self.ollama_host} to {candidate_host}")
                                self.ollama_host = candidate_host
                            model_lookup = set(models) | {m.split(":")[0] for m in models}
                            if self.director_model not in model_lookup:
                                for cand in ("qwen3.5:9b", "ronbun", "qwen2.5:14b"):
                                    if cand in model_lookup:
                                        self.director_model = cand
                                        break
                            if self.writer_model not in model_lookup:
                                for cand in ("shosetsu", "gemma4:12b", "gemma2:9b"):
                                    if cand in model_lookup:
                                        self.writer_model = cand
                                        break
                            return {
                                "online": True,
                                "host": self.ollama_host,
                                "models": models,
                                "director_ready": self.director_model in model_lookup,
                                "writer_ready": self.writer_model in model_lookup,
                                "draw_things_online": dt_status.get("online", False),
                                "draw_things_host": self.draw_things_host,
                                "draw_things_model": dt_status.get("model", ""),
                            }
            except Exception as e:
                last_err = e
                logger.debug(f"LLM check failed on {candidate_host}: {e}")
        return {
            "online": False,
            "host": self.ollama_host,
            "models": [],
            "error": str(last_err) if last_err else "Unreachable",
            "director_ready": False,
            "writer_ready": False,
            "draw_things_online": dt_status.get("online", False),
            "draw_things_host": self.draw_things_host,
            "draw_things_model": dt_status.get("model", ""),
        }

    def call_ollama_chat(
        self,
        model: str,
        messages: List[Dict[str, str]],
        temperature: float = 0.7,
        num_predict: int = 2000,
        num_ctx: int = 4096,
        timeout: int = 900,
        max_retries: int = 3,
        keep_alive: Optional[Any] = None,
        response_format: Optional[Any] = None,
    ) -> str:
        """
        Calls either Ollama (/api/chat on rtx5060lp:11434) or LM Studio OpenAI API
        (/v1/chat/completions on sff7020:1234 with reasoning_effort='none'), with automatic failover.
        """
        if model.split(":")[0] == "shosetsu":
            opts: Dict[str, Any] = {"num_predict": num_predict}
        else:
            opts = {
                "temperature": temperature,
                "num_predict": num_predict,
                "num_ctx": num_ctx,
                "repeat_penalty": 1.12,
            }
        ollama_payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "think": False,
            "options": opts,
        }
        if keep_alive is not None:
            ollama_payload["keep_alive"] = keep_alive
        if response_format is not None:
            ollama_payload["format"] = response_format

        hosts_to_try = [self.ollama_host] + [h for h in self.ollama_hosts if h != self.ollama_host]
        last_err: Optional[Exception] = None
        for attempt in range(1, max_retries + 1):
            for host in hosts_to_try:
                try:
                    if self._is_openai_compatible_host(host):
                        url = f"{host}/v1/chat/completions"
                        oai_messages = list(messages)
                        if not any(m.get("role") == "system" for m in oai_messages):
                            oai_messages.insert(0, {"role": "system", "content": WRITER_SYSTEM_PROMPT})
                        oai_payload = {
                            "model": self.lm_studio_model,
                            "messages": oai_messages,
                            "temperature": temperature,
                            "max_tokens": num_predict,
                            "reasoning_effort": "none",
                            "stream": False,
                        }
                        req = urllib.request.Request(
                            url,
                            data=json.dumps(oai_payload).encode("utf-8"),
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        with urllib.request.urlopen(req, timeout=timeout) as res:
                            body = json.loads(res.read().decode("utf-8", errors="ignore"))
                            if host != self.ollama_host:
                                logger.info(f"Switched active LLM host to {host} (LM Studio: {self.lm_studio_model})")
                                self.ollama_host = host
                            self.last_used_node = self._node_name_for_host(host)
                            choices = body.get("choices", [])
                            if choices:
                                msg_obj = choices[0].get("message", {})
                                content = (msg_obj.get("content") or "").strip()
                                if content:
                                    return content
                            raise RuntimeError(f"Empty content from LM Studio @ {host}")
                    else:
                        url = f"{host}/api/chat"
                        req = urllib.request.Request(
                            url,
                            data=json.dumps(ollama_payload).encode("utf-8"),
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        with urllib.request.urlopen(req, timeout=timeout) as res:
                            body = json.loads(res.read().decode("utf-8", errors="ignore"))
                            if host != self.ollama_host:
                                logger.info(f"Switched active Ollama host to {host}")
                                self.ollama_host = host
                            self.last_used_node = self._node_name_for_host(host)
                            return body.get("message", {}).get("content", "").strip()
                except Exception as e:
                    last_err = e
                    logger.warning(f"LLM chat call ({model} @ {host}) attempt {attempt}/{max_retries} failed: {e}")
            if attempt < max_retries:
                time.sleep(5 * attempt)
        raise RuntimeError(f"LLM chat call ({model}) failed after {max_retries} attempts across {hosts_to_try}: {last_err}")

    def _clean_llm_output(self, text: str) -> str:
        """Removes <think> blocks, markdown code fences, unwanted meta scene headers, and repetition loops."""
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
        if text.startswith("```markdown"):
            text = text[len("```markdown"):].strip()
        if text.startswith("```"):
            text = text[3:].strip()
        if text.endswith("```"):
            text = text[:-3].strip()
        text = re.sub(r"^[ \t]*#+[ \t]*(\*\s*\*\s*\*)[ \t]*$", r"\1", text, flags=re.MULTILINE)
        text = re.sub(r"^[ \t]*#+[ \t]*\*+[ \t]*$", "* * *", text, flags=re.MULTILINE)
        text = re.sub(
            r"^[ \t]*(?:#+[ \t]*)?[【\[（(]?(?:第\s*[0-9一二三四五六七八九十]+\s*(?:シーン|幕|章|部|節)|シーン\s*[0-9一二三四五六七八九十]+)[】\]）)]?(?:[：:\s—―-].*)?$",
            "",
            text,
            flags=re.MULTILINE,
        )
        seen_long_lines = set()
        deduped_lines = []
        for line in text.splitlines():
            s = line.strip()
            if len(s) >= 35 and s not in ("* * *", "---"):
                if s in seen_long_lines:
                    continue
                seen_long_lines.add(s)
            deduped_lines.append(line)
        return "\n".join(deduped_lines).strip()

    def _build_character_context(self, work: Dict[str, Any]) -> str:
        """Extracts matching character profiles from lorebook or falls back to work metadata."""
        chars = self.lorebook.get("characters", [])
        protag_name = work.get("protagonist", "").split("（")[0].strip()
        mentor_name = work.get("mentor", "").split("（")[0].strip()

        matched = []
        for c in chars:
            cname = c.get("name", "")
            if (protag_name and protag_name in cname) or (mentor_name and mentor_name in cname):
                matched.append(
                    f"- **{c['name']}**（{c.get('role', '')} / {c.get('affiliation', '')}）\n"
                    f"  ・性格: {c.get('personality', '')}\n"
                    f"  ・外見: {c.get('appearance', '')}\n"
                    f"  ・話し方・口調サンプル: {c.get('speech_style', '')}"
                )

        if not matched:
            matched.append(
                f"- **主人公（女子高校生）**: {work.get('protagonist', '天野 陽葵（高校2年生）')}\n"
                f"  ・好奇心旺盛で素直な高校生。理系進学や大学の研究室、または将来「数学・情報・理科の先生（教員）」や研究者になる道に憧れと少しの不安を抱いている。\n"
                f"- **メンター（大学の先輩・女性研究者・教職課程履修生）**: {work.get('mentor', '白石 凛（大学院生）')}（{work.get('faculty', '理学部')}）\n"
                f"  ・研究と教育を心から楽しむ知的で優しいお姉さん。専門知識を日常の美しい比喩でわかりやすく教えてくれる。"
            )
        return "\n".join(matched)

    def fetch_verified_references_for_work(self, work: Dict[str, Any]) -> List[Dict[str, str]]:
        """
        Pre-fetches 3 100% real, DOI-verified scientific papers from Crossref for the episode.
        """
        queries = work.get("crossref_queries", [])
        verified_papers: List[Dict[str, str]] = []
        used_dois: set = set()

        for q_item in queries:
            tech_label = q_item.get("label", work.get("theme", "先端科学"))
            query_str = q_item.get("query", "")
            if not query_str:
                continue
            logger.info(f"Pre-fetching verified Crossref paper for [{tech_label}]...")
            paper = query_crossref_verified_paper(query_str, tech_label=tech_label, used_dois=used_dois)
            if paper:
                logger.info(
                    f"  -> Verified real paper: {paper['authors']} ({paper['year']}) "
                    f"'{paper['title'][:55]}...' [{paper['doi_url']}]"
                )
                verified_papers.append(paper)
            else:
                short_q = " ".join(query_str.split()[:4])
                paper = query_crossref_verified_paper(short_q, tech_label=tech_label, used_dois=used_dois)
                if paper:
                    verified_papers.append(paper)

        if not verified_papers:
            # Fallback universal query
            fallback_p = query_crossref_verified_paper(
                "Jumper Hassabis Highly accurate protein structure prediction with AlphaFold Nature 2021",
                tech_label=work.get("theme", "先端科学"),
                used_dois=used_dois,
            )
            if fallback_p:
                verified_papers.append(fallback_p)

        return verified_papers


    NARRATIVE_PATTERNS = [
        {
            "id": "pattern_1_mystery",
            "name": "パターン1：日常の謎・トラブル解決（名探偵型）",
            "instruction": """【プロット構造：パターン1 日常の謎・トラブル解決（名探偵型）】
    - 第1シーン：学校・部活動・身近な日常で起きた不可解なトラブルや謎（例：機器の異常、植物や素材の奇妙な変化、データの矛盾、実験の思わぬ破綻）が発生し、主人公が首を傾げながら研究室へ持ち込む。
    - 第2シーン：メンター（助教や先輩）と共に現場検証・初期観測・数理モデル化。一見無関係に見える最新科学の知見（要素1・2）が事件の糸口になる。
    - 第3シーン：実験室の高度な分析装置やシミュレーション（要素3）を駆使し、謎の背後にある「目に見えない科学法則」を鮮やかに解き明かすカタルシス。
    - 第4シーン：事件が解決して日常が戻り、「身の回りの謎を科学の眼で解き明かす面白さ」と、それを誰かに伝え導く教職・研究への憧れを胸に夕暮れの帰路につく。"""
        },
        {
            "id": "pattern_3_festival",
            "name": "パターン3：文化祭・オープンキャンパスの出展バトル（お祭り・エンタメ型）",
            "instruction": """【プロット構造：パターン3 文化祭・オープンキャンパスの出展バトル（お祭り・エンタメ型）】
    - 第1シーン：学校の文化祭展示や大学オープンキャンパスの企画段階。「難しい数理・科学を、小さな子どもや文系の友達にどう伝えれば感動してもらえるか？」という伝え方の壁に直面する。
    - 第2シーン：メンターと共に、身近な材料を使った体験型デモや視覚的トリック、インタラクティブな実験装置を試作・検証（要素1・2）。「ただ正確なだけでなく、相手の目を輝かせるには？」と試行錯誤。
    - 第3シーン：最先端理論の本質（要素3）を思いもよらない直感的なメタファーや体験に落とし込むブレイクスルー。「伝えることこそが、自分自身の理解を深めるんだ」という実感。
    - 第4シーン：展示は大成功し、来場者の笑顔と歓声に包まれる。未来の先生（教育者）として「知る歓びの種を蒔く人になりたい」という強い確信を抱く。"""
        },
        {
            "id": "pattern_4_rival",
            "name": "パターン4：ライバル・天敵との衝突と共闘（ライバル対決型）",
            "instruction": """【プロット構造：パターン4 ライバル・天敵との衝突と共闘（ライバル対決型）】
    - 第1シーン：別のアプローチや考え方を持つ強気なライバル生徒（または隣の研究室の仲間）が登場。同じ科学現象や課題の解釈を巡って意見が真っ向から対立し、火花を散らす。
    - 第2シーン：メンターが温かく見守る中、お互いの仮説を検証するための対抗実験やシミュレーション勝負を開始（要素1・2）。それぞれの長所と盲点が見えてくる。
    - 第3シーン：予期せぬ実験結果に双方が行き詰まる中、お互いのデータを組み合わせることで初めて核心の真理（要素3）に到達。対立を越えてハイタッチする最高の共闘。
    - 第4シーン：「あいつがいたからここまで来られた」。良きライバルと認め合い、多様な視点を認め合える教育者・研究者への道を笑顔で語り合う。"""
        },
        {
            "id": "pattern_5_comeback",
            "name": "パターン5：落ちこぼれ・挫折からの大逆転（リベンジ・覚醒型）",
            "instruction": """【プロット構造：パターン5 落ちこぼれ・挫折からの大逆転（リベンジ・覚醒型）】
    - 第1シーン：教科のテストでつまずいたり、部活の実験が失敗続きで「私には理系の才能がないのかも…」と自信を失い、一人研究室の片隅で落ち込んでいる主人公。
    - 第2シーン：メンターが主人公の失敗の原因を優しく肯定し、全く別の身近な日常の比喩や手遊びから理論の直感的なイメージ（要素1・2）を解きほぐす。
    - 第3シーン：主人公ならではの独自の視点（観察眼や素朴な疑問）が、実は教科書を超えた最先端科学（要素3）の本質を突いていたことに気づき、劇的な覚醒と大逆転を果たす。
    - 第4シーン：「つまずいた経験があるからこそ、わからない人の気持ちに寄り添える先生になれる」。挫折を宝物に変えて、前を向いて歩き出す。"""
        },
        {
            "id": "pattern_8_mentoring",
            "name": "パターン8：後輩指導・ミニ先生体験の奮闘（ミニ先生体験型）",
            "instruction": """【プロット構造：パターン8 後輩指導・ミニ先生体験の奮闘（ミニ先生体験型）】
    - 第1シーン：主人公が初めて「教える側」として、科学に苦手意識を持つ後輩や中学生、見学に来た生徒の相談に乗ることに。専門用語ばかり並べて相手を困らせてしまい、自分の未熟さに悩む。
    - 第2シーン：メンターから「教育とは知識の詰め込みではなく、驚きの共有だよ」と助言を受け、最新科学の仕掛け（要素1・2）を使った工夫あふれる教え方を一緒に考案。
    - 第3シーン：工夫を凝らした対話と実験デモ（要素3）を通じて、後輩の目がパッと輝き「分かった！ 面白い！」と叫ぶ感動の瞬間。
    - 第4シーン：後輩を見送った後、自分の心に残る温かい充足感に浸りながら、「やっぱり私、絶対に学校の先生になる！」と確信を持って誓う。"""
        }
    ]


    def generate_plot_with_director(
        self,
        work: Dict[str, Any],
        verified_papers: List[Dict[str, str]],
        custom_instruction: str = "",
    ) -> str:
        """
        Step 1: Uses `qwen3.5:9b` (Director) to create a detailed 4-scene plot blueprint
        ensuring scientific accuracy, character consistency, and narrative arc.
        """
        char_context = self._build_character_context(work)
        tech_lines = []
        for idx, p in enumerate(verified_papers, start=1):
            tech_lines.append(
                f"{idx}. 【科学・数理・情報要素{idx}: {p['tech_label']}】\n"
                f"   - 根拠論文: {p['authors']} ({p['year']}) \"{p['title']}\" (*{p['journal']}*)"
            )
        tech_block = "\n".join(tech_lines)

        world_setting = self.lorebook.get("world_setting", "")
        
        # Determine Narrative Pattern based on episode_num (rotating through patterns 1, 3, 4, 5, 8)
        ep_num = work.get("episode_num", 1)
        pattern_idx = (ep_num - 1) % len(self.NARRATIVE_PATTERNS)
        chosen_pattern = self.NARRATIVE_PATTERNS[pattern_idx]
        logger.info(f"[Narrative Pattern] Episode #{ep_num} -> {chosen_pattern['name']}")
        
        pattern_instruction = chosen_pattern["instruction"]
        custom_block = f"\n【追加オーダー・特記事項】\n{custom_instruction}\n" if custom_instruction else ""

        prompt = f"""あなたは構成作家（{self.director_model}）です。以下のエピソード設定・キャラクター設定・実在の科学論文にもとづき、執筆作家（{self.writer_model}）が情緒豊かなライトノベルを執筆するための**【緻密な4シーン構成プロット設計図】**を作成してください。

【シリーズ世界観】
{world_setting}

【今回のエピソード情報】
- エピソードタイトル案: {work.get('title')}
- 舞台となる大学・学部・研究室: {work.get('faculty')}
- テーマ（数学・情報学・自然科学・教職など）: {work.get('theme')}
- キーワード: {work.get('modern_tech')}
- あらすじ概要: {work.get('summary')}

【登場キャラクター設定（ロアブック）】
{char_context}

【作中に組み込む実在の査読論文・学術ファクト（3点）】
{tech_block}
{custom_block}
【本エピソードで厳格に採用するストーリーパターン】
{pattern_instruction}

【出力してほしい構成案のフォーマット】
1. **TITLE**: 『{work.get('title')}』をベースにした、理系女子が思わず読みたくなる魅力的で詩的な本編タイトル（副題つき。第？話はつけないこと）
2. **第1シーン（日常の疑問とキャンパス・研究室への訪問）**:
   - 季節・時間帯・キャンパスの風景（光や音、匂いなどの五感要素）
   - 主人公の抱える小さな悩みや進路の迷い（研究者になるか、数学・情報・理科の先生になるか等）、研究室へ足を踏み入れるきっかけ
3. **第2シーン（先輩・先生との出会いと最初のデモ・体験）**:
   - メンター（先輩/研究者/教職課程の学生）の登場シーンと印象的な第一声
   - 要素1・2を目で見て体験する実験・数理パズル・シミュレーションの描写、日常の身近な比喩（なぜその現象や数理が成り立つのかの直感的な説明）
4. **第3シーン（学問の核心への驚きとセンス・オブ・ワンダー）**:
   - 主人公の「どうして？」という質問から、要素3（数理・アルゴリズム・分子・物理の仕組み）の核心に触れる対話
   - 「数学や情報、科学って暗記じゃなくて、世界の秘密を解き明かし、誰かに伝えるための言葉なんだ！」と主人公の認識が鮮やかに変わる瞬間
5. **第4シーン（未来への一歩と爽やかな余韻）**:
   - 研究室を出た後の夕暮れ（または星空・帰り道）の情景
   - 「私、この大学で学んで、研究や教育（先生になる道）に挑戦してみたい！」という主人公の前向きな決意と、先輩からの温かいエール
"""
        logger.info(f"[Director: {self.director_model}] Creating structured 4-scene plot for '{work.get('title')}'...")
        raw_plot = self.call_ollama_chat(
            model=self.director_model,
            messages=[
                {"role": "system", "content": DIRECTOR_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            temperature=0.6,
            num_predict=2200,
            num_ctx=8192,
        )
        return self._clean_llm_output(raw_plot)

    def generate_prose_with_writer(
        self,
        work: Dict[str, Any],
        plot_blueprint: str,
        verified_papers: List[Dict[str, str]],
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> Tuple[str, str]:
        """
        Step 2: Uses `gemma4:12b` (Writer) to write the actual sensory-rich light novel prose
        in two parts (Part 1: Scenes 1-2, Part 2: Scenes 3-4) following the Director's plot.
        Returns (story_body, episode_title).
        """
        char_context = self._build_character_context(work)

        # Extract title if present in plot_blueprint
        episode_title = work.get("title", "放課後サイエンス・キャンパス")
        for line in plot_blueprint.splitlines()[:8]:
            if "TITLE" in line or "タイトル" in line:
                m = re.search(r"[:：]\s*(.+)$", line)
                if m:
                    cand = m.group(1).strip(" 『』\"'*")
                    cand = re.sub(r"^【第\s*\d+\s*話】\s*", "", cand).strip()
                    if len(cand) >= 4:
                        episode_title = cand
                        break

        part1_prompt = f"""あなたは表現力豊かな執筆作家（{self.writer_model}）です。
構成作家（{self.director_model}）が作成した以下の【プロット設計図】と【キャラクター設定】をもとに、理系女子が大学に行きたくなる爽やかで情緒豊かな科学・数理・情報ライトノベルの**【前半パート（第1シーン・第2シーン：目標1,800〜2,200文字）】**を執筆してください。

※重要：物語全体を前半・後半の2回に分けて執筆します。今回の出力では**絶対に物語を完結させず（『（了）』と書かず）**、第2シーンの実験・数理モデル・シミュレーションで美しい現象が目の前に現れ、主人公が「えっ、どうしてこんなことが起きるんですか！？」と目を輝かせた場面で後半へバトンを渡してください。

【エピソード基本設定】
- タイトル: {episode_title}
- 舞台: {work.get('faculty')}
- テーマ: {work.get('theme')}
- あらすじ: {work.get('summary')}

【キャラクター設定】
{char_context}

【構成作家（{self.director_model}）によるプロット設計図】
{plot_blueprint}

【前半パート（第1シーン・第2シーン）の執筆ルール】
1. 1行目には `TITLE: {episode_title}` の形式でタイトルのみを出力してください（第？話はつけないこと）。
2. 続けて、小説本文（第1シーン：キャンパスの風景と主人公の訪問）を書き始めてください。「第1シーン」「【起】」などの見出しは絶対に入れず、美しい地の文とセリフだけで紡いでください。
3. 第1シーンと第2シーンの間には `* * *` を1行入れてください。
4. 五感（光の粒、黒板のチョークの音、モニターの輝き、ガラス器具の透明感、紅茶の香り）を豊かに描写し、登場人物の掛け合いを生き生きと書いてください。"""

        if progress_callback:
            progress_callback(f"執筆作家 ({self.writer_model}) が前半パート（第1・第2シーン）を執筆中...")
        logger.info(f"[Writer: {self.writer_model}] Writing Novel Prose Part 1 (Scenes 1 & 2)...")
        is_shosetsu = self.writer_model.split(":")[0] == "shosetsu"
        part1_messages = (
            [{"role": "user", "content": part1_prompt}]
            if is_shosetsu
            else [
                {"role": "system", "content": WRITER_SYSTEM_PROMPT},
                {"role": "user", "content": part1_prompt},
            ]
        )
        raw_part1 = self.call_ollama_chat(
            model=self.writer_model,
            messages=part1_messages,
            temperature=0.78,
            num_predict=1800,
            num_ctx=4096,
        )
        cleaned_part1 = self._clean_llm_output(raw_part1)

        p1_lines = []
        for idx, line in enumerate(cleaned_part1.splitlines()):
            stripped = line.strip()
            if idx < 4 and (stripped.startswith("TITLE:") or stripped.startswith("# ")):
                cand = re.sub(r"^(?:TITLE:|#+)\s*", "", stripped).strip(" 『』\"'*")
                cand = re.sub(r"^【第\s*\d+\s*話】\s*", "", cand).strip()
                if cand:
                    episode_title = cand
                continue
            if stripped in ("（了）", "(了)", "（完）"):
                continue
            p1_lines.append(line)
        part1_body = "\n".join(p1_lines).strip()
        part1_tail = part1_body[-450:] if len(part1_body) > 450 else part1_body

        part2_prompt = f"""以下の設定・プロット設計図・直前の本文（前半の末尾）を引き継ぎ、小説『{episode_title}』の**【後半パート（第3シーン・第4シーン：1,200〜1,600文字）】**を執筆し、物語を感動的に完結させてください。

【キャラクター設定】
{char_context}

【プロット設計図】
{plot_blueprint}

【直前の本文（前半の末尾）】
{part1_tail}

【後半パート（第3シーン・第4シーン）の執筆ルール】
1. タイトルは書かず、直前の本文のすぐ後に続く小説本文（第3シーン：数理・情報・科学の仕組みのやさしい解き明かしと主人公の感動）から自然に書き始めてください。
2. 前半の登場人物の口調・一人称・名前を維持してください。
3. 第3シーンと第4シーンの間には `* * *` を1行入れてください（「第3シーン」等の見出しは禁止）。
4. 第4シーンでは、主人公が未来への一歩を踏み出す爽やかで温かい余韻を描き、最後は必ず `（了）` で締めくくってください。"""

        if progress_callback:
            progress_callback(f"執筆作家 ({self.writer_model}) が後半パート（第3・第4シーン）を執筆中...")
        logger.info(f"[Writer: {self.writer_model}] Writing Novel Prose Part 2 (Scenes 3 & 4)...")
        part2_messages = (
            [{"role": "user", "content": part2_prompt}]
            if is_shosetsu
            else [
                {"role": "system", "content": WRITER_SYSTEM_PROMPT},
                {"role": "user", "content": part2_prompt},
            ]
        )
        raw_part2 = self.call_ollama_chat(
            model=self.writer_model,
            messages=part2_messages,
            temperature=0.78,
            num_predict=1800,
            num_ctx=4096,
            keep_alive=0,
        )
        cleaned_part2 = self._clean_llm_output(raw_part2)
        p2_lines = []
        for line in cleaned_part2.splitlines():
            stripped = line.strip()
            if "【高校生のための" in stripped or "【作中科学の" in stripped or "【引用・参考文献" in stripped or "【理系女子のための" in stripped:
                break
            if stripped.startswith("TITLE:"):
                continue
            p2_lines.append(line)
        part2_body = "\n".join(p2_lines).strip()

        story_body = f"{part1_body}\n\n* * *\n\n{part2_body}".strip()
        story_body = re.sub(r"(\*\s*\*\s*\*\s*\n+){2,}", "* * *\n\n", story_body)
        story_body = re.sub(r"https?://\S+", "", story_body)
        if not story_body.endswith("（了）"):
            story_body = story_body.rstrip() + "\n\n（了）"

        return story_body, episode_title

    def generate_science_guide_with_director(
        self,
        work: Dict[str, Any],
        episode_title: str,
        verified_papers: List[Dict[str, str]],
    ) -> str:
        """
        Step 3: Uses `qwen3.5:9b` (Director) to write an accurate, inspiring
        "Science Column, University Lab & Career Guide (including Teaching License path) for High School Girls"
        grounded in the 3 verified papers.
        """
        tech_lines = []
        for idx, p in enumerate(verified_papers, start=1):
            tech_lines.append(
                f"{idx}. **{p['tech_label']}**\n"
                f"   - 実在根拠論文: {p['authors']} ({p['year']}) \"{p['title']}\" (*{p['journal']}*)"
            )
        tech_block = "\n".join(tech_lines)

        prompt = f"""先ほど完成したライトノベル『{episode_title}』（舞台：{work.get('faculty')}／テーマ：{work.get('theme')}）の読者（理系に興味がある女子中高生）に向けて、構成作家（{self.director_model}）として**【理系女子のためのやさしい最新科学・数理・情報コラム＆大学研究室・キャリアガイド】**を執筆してください。

【解説する3つの最新トピックと実在根拠論文】
{tech_block}

【出力フォーマット（以下の形式のみを出力し、URLや参考文献リストは書かないでください）】
物語に登場した『{work.get('theme')}』は、すべて実際の大学や研究機関で進められている本物の最先端の学問です。高校の数学・情報・理科（物理・化学・生物・地学）とどう繋がっているのか、一緒に見てみましょう！

1. **{verified_papers[0]['tech_label']}**
   - **どんな仕組み？（やさしい解説）**: （専門知識がなくてもワクワクしながら理解できるように、仕組みを平易かつ正確に解説）
   - **高校の科目（数学・情報・理科）とのつながり＆未来への応用**: （高校のどの分野の発展か、将来どんな社会や未来をつくるかを解説）

2. **{verified_papers[min(1, len(verified_papers)-1)]['tech_label']}**
   - **どんな仕組み？（やさしい解説）**: （平易でわかりやすい解説）
   - **高校の科目（数学・情報・理科）とのつながり＆未来への応用**: （将来への応用と魅力）

3. **{verified_papers[min(2, len(verified_papers)-1)]['tech_label']}**
   - **どんな仕組み？（やさしい解説）**: （平易でわかりやすい解説）
   - **高校の科目（数学・情報・理科）とのつながり＆未来への応用**: （将来への応用と魅力）

- **🎓 この学問に出会える大学の学部・学科と、広がる未来のキャリア（研究者・エンジニア・そして『教員（先生）』になる道）**:
  （『{work.get('faculty')}』などの学部・学科でどんな楽しいキャンパスライフや研究が待っているかに加え、大学で本格的な研究に触れながら**「教職課程」を履修して中学校・高校の『数学・情報・理科の先生（教員免許）』を取得し、本物の学問の面白さを次の世代の生徒たちに伝える教員になる道**や、研究者・データサイエンティスト・エンジニアなど多様な理系キャリアの魅力を温かく具体的に紹介）"""

        logger.info(f"[Director: {self.director_model}] Writing Science Column & University/Teacher Career Guide...")
        raw_guide = self.call_ollama_chat(
            model=self.director_model,
            messages=[
                {"role": "system", "content": DIRECTOR_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            temperature=0.5,
            num_predict=1800,
            num_ctx=8192,
        )
        guide_body = self._clean_llm_output(raw_guide)
        guide_body = re.sub(r"^#+.*最新科学.*?\n", "", guide_body).strip()
        guide_body = re.sub(r"###\s*【引用・参考文献.*", "", guide_body, flags=re.DOTALL).strip()
        guide_body = re.sub(r"https?://\S+", "", guide_body)
        return guide_body

    @staticmethod
    def _koma(p1: str, p2: str, p3: str, p4: str) -> str:
        return (
            "Vertical four-panel comic strip, Japanese yonkoma manga layout, 4 rectangular panels stacked vertically from top to bottom with clean white borders separating the panels, full color Japanese anime art style. "
            f"Top panel 1 (Introduction): {p1.strip()} "
            f"Second panel 2 (Development): {p2.strip()} "
            f"Third panel 3 (Climax): {p3.strip()} "
            f"Bottom panel 4 (Resolution): {p4.strip()} "
            "Masterpiece anime comic strip, clean panel division, rich deep colors, high contrast, crisp lines, completely pure illustration, beautiful detailed anime eyes with clear pupils and iris, soft relaxed eyelids, natural warm friendly smiles, sweet gentle expressions, NO speech bubbles, NO text, NO words, NO letters, NO Japanese characters, NO sound effects."
        )

    CURATED_EPISODE_IMAGE_PROMPTS: Dict[str, str] = {
        "ep01-bioluminescence-plant": _koma.__func__(
            "a high school girl arriving at a sunlit university science campus with curiosity.",
            "the girl meets a warmly smiling female researcher in a botany laboratory with emerald petunias.",
            "close-up of both smiling happily as they examine the glowing bioluminescent plant in a glass flask.",
            "both the high school girl and female researcher smiling joyfully together under the evening starry sky, looking toward the future.",
        ),
        "ep02-crispr-butterfly-structural-color": _koma.__func__(
            "a high school girl entering a university biology lab filled with warm afternoon sunlight.",
            "a smiling female researcher introduces optical microscope slides and butterfly specimens.",
            "both smiling in wonder at an iridescent metallic-blue Morpho butterfly structural color shimmering near an optical prism.",
            "both smiling warmly side by side with hopeful expressions by the twilight window.",
        ),
        "ep03-mrna-lipid-nanoparticle-delivery": _koma.__func__(
            "a high school girl visiting a modern pharmaceutical science building.",
            "a female researcher in a lab coat enthusiastically demonstrating microfluidic glass tubes.",
            "both smiling brightly at translucent glowing spherical lipid nanoparticle molecular models on the workbench.",
            "both smiling together looking toward the future of medicine under soft evening lights.",
        ),
        "ep04-math-topology-knot-teacher": _koma.__func__(
            "a high school girl looking puzzled at geometric diagrams in a math seminar room.",
            "a smiling female mathematics mentor researcher offering colorful braided ribbons with an encouraging smile.",
            "both smiling happily as they manipulate colorful topological knot loops and Möbius strip rings.",
            "both smiling warmly in front of the sunlit blackboard with newfound love for mathematics.",
        ),
        "ep05-alphafold-informatics-teacher": _koma.__func__(
            "a high school girl arriving at a university bioinformatics computer workstation studio.",
            "a female researcher enthusiastically pointing toward an open workspace with molecular graphics.",
            "both smiling in awe at a colorful 3D folded protein ribbon model with teal and coral alpha-helices.",
            "both smiling brightly together looking forward to careers in data science and teaching.",
        ),
        "ep06-quantum-cryptography-math-informatics": _koma.__func__(
            "a high school girl stepping into an optics and quantum information laboratory.",
            "a smiling female researcher adjusting optical mirrors and crystal prisms on an optical table.",
            "both smiling in wonder at a delicate cyan and magenta entangled laser beam splitting across crystals.",
            "both smiling joyfully side by side in the twilight laboratory holding optical lenses.",
        ),
        "ep07-exoplanet-jwst-science-teacher": _koma.__func__(
            "a high school girl climbing up the stairs of a university astronomical observatory dome.",
            "a female astronomy researcher pointing toward the opening slit of the dome under twilight.",
            "both smiling in delight beside a gleaming golden hexagonal segmented telescope mirror model.",
            "both looking up with gentle joyful smiles at the vast starry sky filled with shining exoplanets.",
        ),
        "ep08-network-science-math-modeling": _koma.__func__(
            "a high school girl entering a bright applied mathematics lounge with curiosity.",
            "a smiling female mentor researcher showing natural graph patterns and complex systems.",
            "both smiling happily at an illuminated 3D geometric network sculpture of glowing golden nodes and connecting lines.",
            "both smiling warmly together by the sunny window inspired by the harmony of network mathematics.",
        ),
        "ep09-spider-silk-biomaterials": _koma.__func__(
            "a high school girl arriving at a high-tech polymer biomaterials laboratory.",
            "a smiling female researcher presenting natural silk cocoons and spinning micro-needles.",
            "both smiling with delight as they examine a shimmering golden artificial spider-silk spool glistening in the light.",
            "both smiling proudly together side by side, looking forward to sustainable future engineering.",
        ),
        "ep10-perovskite-solar-window": _koma.__func__(
            "a cute high school girl with charming facial features and clear sparkling anime eyes, arriving at a bright renewable energy and materials chemistry laboratory with an intrigued happy smile.",
            "a smiling female researcher with neat glasses and clear bright eyes demonstrating thin film coating techniques on glass substrates.",
            "both characters smiling brightly with beautiful clear eyes as they hold up a thin flexible ruby-amber translucent perovskite solar film catching golden sunlight.",
            "both smiling warmly side by side with clean energy dreams shining in their clear sparkling eyes.",
        ),
        "ep11-sleep-glymphatic-memory-consolidation": _koma.__func__(
            "a high school girl with dark hair arriving at a quiet medical neuroscience and sleep laboratory at twilight with a thoughtful expression.",
            "a smiling female professor wearing glasses and white lab coat showing a luminous display illustrating clear water waves flowing through cellular spaces.",
            "both smiling in wonder examining an exquisite translucent crystal brain sculpture softly glowing with flowing sapphire-blue liquid streams and golden floating particles.",
            "both smiling brightly and warmly side by side by the dawn window, completely refreshed and inspired by brain science.",
        ),
        "ep12-environmental-dna-ocean-ecology": _koma.__func__(
            "a high school girl walking onto a marine biology research deck overlooking a sparkling blue bay.",
            "a smiling female marine ecologist demonstrating water sampling filters and DNA sequencing tubes.",
            "both smiling with joy as they hold a clear glass seawater sample bottle glittering in the ocean breeze.",
            "both smiling side by side gazing out at the vast ocean horizon under bright sunny skies.",
        ),
        "ep13-neural-symbolic-logic-math-teacher": _koma.__func__(
            "a high school girl entering a warm wooden math and AI seminar room.",
            "a smiling female researcher showing geometric logic puzzles and symbolic reasoning models.",
            "both smiling happily as they assemble translucent geometric polyhedron crystal models in golden sunlight.",
            "both smiling warmly with confidence in logic and mathematics by the afternoon window.",
        ),
        "ep14-statistical-mechanics-chaos-physics-teacher": _koma.__func__(
            "a high school girl visiting a classic physics and dynamics laboratory.",
            "a female physics researcher setting up a brass double pendulum and fluid dynamics apparatus.",
            "both smiling in fascination at swirling iridescent soap-film convection patterns and chaotic trajectories glowing in sunlight.",
            "both smiling joyfully side by side, discovering the hidden beauty within chaos physics.",
        ),
        "ep15-bionanotechnology-synthetic-genetics-materials": _koma.__func__(
            "a cute high school girl with soft gentle eyes and a curious warm smile, arriving at a sunlit synthetic genetics and bio-nanotechnology lab.",
            "a friendly female researcher with kind smiling eyes and relaxed expression, presenting natural nacre sea shells and colorful molecular models of mother-of-pearl.",
            "both characters smiling delightfully with sweet gentle faces, observing an iridescent pearl-like bioengineered shell model beside colorful DNA models.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and happy, sweet smiles under soft afternoon light.",
        ),
        "ep16-topological-data-analysis-persistent-homology": _koma.__func__(
            "a high school girl visiting an advanced data science and applied topology studio.",
            "a smiling female data scientist presenting glowing 3D topological wireframe shapes and manifolds.",
            "both smiling happily examining a 3D simplicial complex crystal sculpture and torus models catching warm light.",
            "both smiling brightly side by side with newfound appreciation for abstract geometry.",
        ),
        "ep17-dna-origami-molecular-robotics": _koma.__func__(
            "a high school girl entering a molecular robotics laboratory with colorful paper cranes.",
            "a smiling female researcher demonstrating nanoscale self-folding DNA nanostructures.",
            "both smiling in delight as they hold folded origami paper beside a glowing nanoscale DNA box model.",
            "both smiling joyfully side by side inspired by the union of traditional origami and molecular robotics.",
        ),
        "ep18-gravitational-waves-laser-interferometer": _koma.__func__(
            "a high school girl visiting a precision laser optics and gravitational wave laboratory.",
            "a female astrophysics researcher demonstrating ultra-quiet vibration isolation pendulums.",
            "both smiling in awe beside a suspended sapphire mirror pendulum reflecting emerald laser beams.",
            "both smiling warmly side by side, listening to the cosmic ripples of the universe.",
        ),
        "ep19-mof-porous-coordination-polymers-carbon-capture": _koma.__func__(
            "a high school girl arriving at a coordination chemistry and molecular sponge laboratory.",
            "a smiling female chemist presenting porous crystals capable of trapping carbon dioxide.",
            "both smiling in wonder at a turquoise-blue porous crystal lattice MOF model catching bright afternoon sunlight.",
            "both smiling brightly together side by side, dreaming of a greener future for our planet.",
        ),
        "ep20-turing-pattern-reaction-diffusion-math-biology": _koma.__func__(
            "a high school girl entering a mathematical biology laboratory.",
            "a smiling female mentor researcher showing natural seashell patterns and swirling reaction-diffusion liquid patterns in shallow dishes.",
            "both smiling happily observing seashells with intricate stripe patterns beside a ripple wave petri dish.",
            "both smiling warmly side by side with deep admiration for the mathematical patterns of nature.",
        ),
        "ep21-compressed-sensing-black-hole-imaging-informatics": _koma.__func__(
            "a high school girl arriving at an astrophysics informatics lab at dusk.",
            "a female researcher demonstrating sparse modeling and radio telescope image reconstruction.",
            "both smiling in wonder beside a glowing golden ring model of a black hole shadow and miniature radio dish.",
            "both smiling joyfully together side by side under the darkening twilight sky.",
        ),
        "ep22-ips-organoid-regenerative-medicine-pharmacology": _koma.__func__(
            "a high school girl visiting a bright regenerative medicine and stem cell lab.",
            "a smiling female pharmacologist preparing culture dishes and stereo microscopes.",
            "both smiling in joy observing tiny organoid tissues softly glowing with warm ruby-pink light in a culture dish.",
            "both smiling warmly together side by side, inspired by the future of personalized medicine.",
        ),
        "ep23-topological-insulator-spintronics-physics": _koma.__func__(
            "a high school girl entering a quantum materials and solid-state physics lab.",
            "a smiling female physicist presenting crystal specimens and electronic surface band models.",
            "both smiling in amazement examining a metallic bismuth-telluride crystal and a glowing Dirac cone sculpture.",
            "both smiling brightly side by side with excitement for next-generation quantum technology.",
        ),
        "ep24-click-chemistry-bioorthogonal-reaction": _koma.__func__(
            "a high school girl visiting a chemical biology and click chemistry laboratory.",
            "a female researcher demonstrating snap-together bioorthogonal reaction mechanisms.",
            "both smiling with delight as they snap together interlocking colorful molecular ring models beside fluorescent flasks.",
            "both smiling warmly side by side, proud of the elegant power of molecular chemistry.",
        ),
        "ep25-fourier-transform-music-acoustics-math-teacher": _koma.__func__(
            "a high school girl holding a violin entering a sunlit acoustics and mathematics room.",
            "a smiling female researcher listening to violin tones and analyzing soundwave harmonics.",
            "both smiling happily beside golden harmonic wave sculptures resonating with musical pitch in afternoon light.",
            "both smiling joyfully side by side, celebrating the beautiful harmony of music and mathematics.",
        ),
        "ep26-optogenetics-channelrhodopsin-neuroscience": _koma.__func__(
            "a high school girl arriving at an optogenetics neurobiology laboratory.",
            "a female neuroscientist presenting green microalgae flasks and optical fiber switches.",
            "both smiling in wonder as a delicate sapphire-blue fiber-optic light beam activates channelrhodopsin models.",
            "both smiling brightly together side by side, fascinated by the light switches of the brain.",
        ),
        "ep27-autonomous-driving-slam-bayesian-informatics": _koma.__func__(
            "a high school girl visiting an autonomous robotics and artificial intelligence laboratory.",
            "a smiling female roboticist demonstrating mapping algorithms and Bayesian sensor estimation.",
            "both smiling with joy beside a compact wheeled autonomous rover robot with a spinning silver LiDAR sensor.",
            "both smiling warmly side by side with confidence in robotics and engineering.",
        ),
        "ep28-ice-core-paleoclimate-isotope-earth-science": _koma.__func__(
            "a high school girl in a winter jacket entering a paleoclimate ice-core laboratory.",
            "a smiling female geochemist preparing cold-storage Antarctic ice specimens.",
            "both smiling in awe as they examine a cylindrical Antarctic ice core sparkling with ancient atmospheric air bubbles.",
            "both smiling warmly side by side, reading eighty-thousand years of Earth history.",
        ),
        "ep29-artificial-photosynthesis-photocatalyst-chemistry": _koma.__func__(
            "a cute high school girl with soft gentle eyes and a friendly warm smile, arriving at a sunlit solar chemistry and artificial photosynthesis laboratory.",
            "a kind female researcher with gentle smiling eyes, demonstrating titanium photocatalyst electrodes submerged in clean water.",
            "both smiling in delight with sweet, kind expressions, watching sparkling hydrogen and oxygen bubbles rising from an emerald-titanium leaf plate in a glass reactor.",
            "both characters smiling gently and warmly side by side with soft, kind eyes and peaceful, sweet happy smiles, basking in gentle warm afternoon sunlight.",
        ),
        "ep30-graph-theory-four-color-theorem-math-teacher": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a sketchbook, entering a sunlit mathematics seminar room.",
            "a smiling female mathematics mentor researcher in glasses demonstrating geometric graph theory networks with chalk on a blackboard.",
            "both characters smiling happily side by side as they color a complex planar map on the wooden desk using exactly four vibrant pastel markers.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and happy, sweet smiles beside colorful graph diagrams in warm afternoon light.",
        ),
        "ep31-exoplanet-transit-spectroscopy-astronomy": _koma.__func__(
            "a cute high school girl with soft gentle eyes and a warm smile arriving at an astronomical observatory roof at twilight.",
            "a smiling female astronomer demonstrating optical telescope monitors and periodic transit light curves with gentle friendly eyes.",
            "both characters smiling in wonder looking at a holographic model of a distant exoplanet transiting across a glowing golden star.",
            "both characters smiling peacefully and joyfully together side by side with soft, kind eyes under a starry night sky sparkling with distant constellations.",
        ),
        "ep32-gut-microbiome-brain-axis-bioscience": _koma.__func__(
            "a cute high school girl with soft gentle eyes and a cheerful warm smile visiting a bright bioscience and microbiome research laboratory.",
            "a kind female researcher with gentle smiling eyes explaining beneficial gut flora and neurotransmitter models with microscope slides.",
            "both characters smiling with sweet, delightful expressions observing colorful translucent probiotic bacterial models and healthy gut-brain communication diagrams.",
            "both characters smiling warmly and happily side by side with soft, kind eyes and natural sweet smiles in gentle sunlit science laboratory.",
        ),
        "ep33-origami-engineering-miura-ori-space-solar-sail": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a colorful folded origami paper, arriving at an aerospace engineering lab.",
            "a smiling female engineering mentor with kind friendly eyes demonstrating deployable space solar sail panels and geometric tessellations.",
            "both characters smiling in wonder and joy as they gently pull the diagonal corners of an accordion-folded silver Miura-ori solar panel model.",
            "both characters smiling warmly side by side with soft, kind eyes and peaceful sweet happy smiles beside gleaming metallic origami sculptures in golden afternoon light.",
        ),
        "ep34-bioluminescence-gfp-live-cell-imaging": _koma.__func__(
            "a cute high school girl with soft gentle eyes entering a dim optical microscopy laboratory with a curious warm smile.",
            "a kind female biology researcher with gentle smiling eyes adjusting a fluorescence microscope glowing with soft emerald light.",
            "both characters smiling in awe and delight watching luminous green fluorescent protein ribbons and glowing live cells sparkling on a high-resolution display.",
            "both characters smiling peacefully and warmly side by side with soft, kind eyes and sweet friendly smiles illuminated by a gentle green emerald glow.",
        ),
        "ep35-error-correcting-codes-reed-solomon-space-probe": _koma.__func__(
            "a cute high school girl with soft gentle eyes looking at a printed QR code banner, visiting an informatics seminar room.",
            "a smiling female computer science professor with kind eyes demonstrating polynomial equations and algebraic matrix codes on a clean whiteboard.",
            "both characters smiling cheerfully side by side as they test digital error correction codes on a laptop beside a metallic space probe model.",
            "both characters smiling warmly and joyfully side by side with soft, kind eyes and peaceful happy smiles in afternoon sunlight.",
        ),
        "ep36-superconductivity-meissner-quantum-levitation": _koma.__func__(
            "a cute high school girl with soft gentle eyes and an eager warm smile, visiting a low-temperature physics laboratory.",
            "a friendly female physicist with kind smiling eyes safely pouring misty white liquid nitrogen into an insulated beaker.",
            "both characters smiling in wonder and delight as a silver neodymium magnet levitates steadily above a frosted black superconductor disc.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet happy smiles beside the floating magnet in golden afternoon light.",
        ),
        "ep37-circadian-rhythm-clock-genes-chronobiology": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a potted morning glory flower, visiting a chronobiology laboratory.",
            "a kind female biology professor with gentle smiling eyes showing a 24-hour molecular clock gene oscillation model on a desk.",
            "both characters smiling with sweet, delightful expressions observing glowing protein rhythm diagrams beside blooming purple morning glory petals.",
            "both characters smiling peacefully and warmly side by side with soft, kind eyes and natural sweet smiles in gentle morning sunlight.",
        ),
        "ep38-causal-inference-natural-experiment-data-science": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a questionnaire chart, entering a sunlit data science seminar room.",
            "a smiling female statistics mentor researcher in glasses demonstrating causal graphs and correlation diagrams on a glass board.",
            "both characters smiling happily side by side comparing colorful ice-cream sales versus temperature scatter plots on a laptop monitor.",
            "both characters smiling warmly and joyfully side by side with soft, kind eyes and peaceful confident smiles beside data charts in afternoon light.",
        ),
        "ep39-metamaterials-acoustic-cloaking-wave-physics": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a shiny musical flute, arriving at an advanced wave physics laboratory.",
            "a smiling female physicist with kind eyes showing microstructured acoustic acoustic metamaterial panels and optical prism arrays.",
            "both characters smiling in wonder and delight watching a laser beam smoothly curve around a metallic cylindrical cloaking shell.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet happy smiles beside gleaming metallic metamaterial models in afternoon light.",
        ),
        "ep40-explainable-ai-medical-imaging-informatics-teacher": _koma.__func__(
            "a cute high school girl with soft gentle eyes entering a bright computer science seminar room.",
            "a smiling female computer science professor with kind eyes demonstrating explainable AI heatmap visualizations on a clear whiteboard.",
            "both characters smiling cheerfully looking at colorful Grad-CAM feature attention heatmaps on a high-resolution workstation display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in gentle sunlit computer laboratory.",
        ),
        "ep41-quantum-teleportation-entanglement-photon-physics": _koma.__func__(
            "a cute high school girl with soft gentle eyes and an eager warm smile, visiting an optical quantum physics laboratory.",
            "a friendly female quantum physicist with kind smiling eyes showing optical fiber splitters and entangled photon laser crystals.",
            "both characters smiling in wonder as twin sapphire-blue laser beams synchronize across a vibration-isolated optical table.",
            "both characters smiling peacefully and happily side by side with soft, kind eyes and sweet gentle smiles under soft twilight laboratory lighting.",
        ),
        "ep42-paleoclimatology-milankovitch-cycles-earth-science": _koma.__func__(
            "a cute high school girl with soft gentle eyes and an eager warm smile, entering an atmospheric and oceanic earth science laboratory.",
            "a friendly female earth scientist with kind smiling eyes pointing at deep-sea sediment core samples and astronomical Milankovitch orbital cycle charts.",
            "both characters smiling in wonder looking at periodic ice age climate curves matching Earth's orbital eccentricity and precession on a dual monitor display.",
            "both characters smiling peacefully and warmly side by side with soft, kind eyes and natural sweet smiles in gentle sunlit earth science laboratory.",
        ),
        "ep43-synthetic-biology-minimal-cell-genome": _koma.__func__(
            "a cute high school girl with soft gentle eyes and a curious warm smile, visiting an advanced synthetic biology laboratory.",
            "a smiling female bioengineering professor with kind eyes explaining synthetic minimal genome design on an illuminated glass board.",
            "both characters smiling cheerfully observing microscopic living artificial JCVI-syn3.0 minimal cells glowing under a fluorescence microscope.",
            "both characters smiling peacefully and happily side by side with soft, kind eyes and sweet gentle smiles in bright sunny biotechnology laboratory.",
        ),
        "ep44-p-vs-np-computational-complexity-math-informatics": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a notebook, visiting a mathematical computer science research seminar room.",
            "a kind female theoretical computer scientist with gentle smiling eyes illustrating P vs NP complexity classes and polynomial reduction graphs on a clean blackboard.",
            "both characters smiling excitedly examining algorithmic verification trees and cryptographic complexity formulas on a laptop screen.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit math and informatics seminar room.",
        ),
        "ep45-higgs-boson-standard-model-particle-physics": _koma.__func__(
            "a cute high school girl with soft gentle eyes and an eager warm smile, visiting a particle physics research center.",
            "a friendly female particle physicist with kind smiling eyes explaining the Higgs field with a bowl of syrup analogy on a whiteboard.",
            "both characters smiling in wonder looking at a colorful LHC collision event display with particle tracks on a large monitor.",
            "both characters smiling peacefully and happily side by side with soft, kind eyes and sweet gentle smiles in a sunlit physics laboratory.",
        ),
        "ep46-transformer-attention-language-model-informatics": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a notebook, entering a bright natural language processing laboratory.",
            "a kind female computer science professor with gentle smiling eyes drawing attention weight lines between words on a clean whiteboard.",
            "both characters smiling excitedly looking at a colorful attention heatmap between words on a laptop screen.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in a sunlit informatics seminar room.",
        ),
        "ep47-lithium-ion-battery-intercalation-chemistry": _koma.__func__(
            "a cute high school girl with soft gentle eyes and a curious warm smile, visiting a battery materials chemistry laboratory.",
            "a smiling female chemistry professor with kind eyes showing a layered crystal structure model with lithium ions on a desk.",
            "both characters smiling cheerfully watching a small coin cell battery power a tiny LED in a bright lab.",
            "both characters smiling peacefully and happily side by side with soft, kind eyes and sweet gentle smiles in a sunny chemistry laboratory.",
        ),
        "ep48-muography-cosmic-ray-imaging-physics": _koma.__func__(
            "a cute high school girl with soft gentle eyes and an eager warm smile, entering a cosmic ray particle physics research center.",
            "a friendly female particle geophysicist with kind smiling eyes pointing at an emulsion plate muon detector and a volcanic cross-section diagram on a whiteboard.",
            "both characters smiling in wonder looking at high-resolution muon radiography density slices of a volcano interior on a wide monitor display.",
            "both characters smiling peacefully and happily side by side with soft, kind eyes and natural sweet smiles in gentle sunlit physics laboratory.",
        ),
        "ep49-catastrophe-theory-bifurcation-nonlinear-math": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a mathematics sketchbook, visiting a differential topology research seminar room.",
            "a kind female mathematician with gentle smiling eyes explaining a 3D folded cusp catastrophe smooth surface model on a table.",
            "both characters smiling excitedly examining nonlinear bifurcation curves and phase transition jump points on a laptop screen.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit mathematical sciences seminar room.",
        ),
        "ep50-cryo-electron-microscopy-structural-biology": _koma.__func__(
            "a cute high school girl with soft gentle eyes and a curious warm smile, visiting an advanced cryo-electron microscopy center.",
            "a smiling female structural biologist with kind eyes explaining rapid ethane plunge freezing and vitreous ice embedding on a glass whiteboard.",
            "both characters smiling cheerfully observing atomic-resolution 3D protein particle reconstructions glowing on a high-definition monitor.",
            "both characters smiling peacefully and happily side by side with soft, kind eyes and sweet gentle smiles in bright sunny structural pharmacology laboratory.",
        ),
        "ep51-seismic-tomography-mantle-plume-earth-interior": _koma.__func__(
            "a cute high school girl with soft gentle eyes and an eager warm smile, entering a geophysics and computational seismology research laboratory.",
            "a friendly female geophysicist with kind smiling eyes explaining 3D seismic wave tomography and mantle plume structures on a clear whiteboard.",
            "both characters smiling in wonder looking at colorful 3D cross-section slices of Earth's mantle and core boundary plumes on a dual monitor display.",
            "both characters smiling peacefully and happily side by side with soft, kind eyes and natural sweet smiles in gentle sunlit geophysics seminar room.",
        ),
        "ep52-soliton-waves-kdv-equation-nonlinear-physics": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a physics notebook, visiting a nonlinear wave dynamics water channel laboratory.",
            "a smiling female mathematical physicist with kind eyes pointing at a solitary soliton wave traveling smoothly in a clear water tank.",
            "both characters smiling cheerfully looking at Korteweg-de Vries equation simulation curves and optical soliton wave pulses on a laptop screen.",
            "both characters smiling peacefully and warmly side by side with soft, kind eyes and sweet gentle smiles in bright sunny physics laboratory.",
        ),
        "ep53-quantum-annealing-ising-combinatorial-optimization": _koma.__func__(
            "a cute high school girl with soft gentle eyes and a curious warm smile, visiting an advanced quantum computing research laboratory.",
            "a kind female quantum computer scientist with gentle smiling eyes explaining quantum tunneling through energy barriers on a clean blackboard.",
            "both characters smiling excitedly examining 3D spin glass energy landscape visualizations and quantum annealing optimization graphs on a workstation monitor.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit quantum informatics seminar room.",
        ),
        "ep54-icecube-neutrino-astronomy-multimessenger-physics": _koma.__func__(
            "a cute high school girl with soft gentle eyes and an eager warm smile, entering an Antarctic neutrino astrophysics research institute.",
            "a friendly female neutrino astrophysicist with kind smiling eyes explaining deep-ice Cherenkov detectors and optical sensors on a clean whiteboard.",
            "both characters smiling in wonder looking at colorful 3D neutrino particle tracks lighting up the South Pole ice grid on a high-resolution display.",
            "both characters smiling peacefully and happily side by side with soft, kind eyes and natural sweet smiles in gentle sunlit astrophysics seminar room.",
        ),
        "ep55-finite-element-method-fluid-structure-applied-math": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a sketching notebook, visiting an applied mathematics and computational mechanics seminar room.",
            "a kind female computational mathematician with gentle smiling eyes showing an airplane wing mesh broken into tiny triangular elements on a whiteboard.",
            "both characters smiling excitedly examining colorful structural stress distribution heatmaps and finite element grid simulations on a workstation screen.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit computational mathematics laboratory.",
        ),
        "ep56-targeted-protein-degradation-protac-chemical-biology": _koma.__func__(
            "a cute high school girl with soft gentle eyes and a curious warm smile, visiting an advanced chemical biology and pharmacology laboratory.",
            "a smiling female chemical biologist with kind eyes explaining two-headed PROTAC molecules recruiting ubiquitin ligases on a clear glass board.",
            "both characters smiling cheerfully observing colorful molecular models of target proteins being guided to cellular proteasome degradation on a dual monitor display.",
            "both characters smiling peacefully and happily side by side with soft, kind eyes and sweet gentle smiles in bright sunny pharmacology laboratory.",
        ),
        "ep57-optical-tweezers-laser-single-molecule-biophysics": _koma.__func__(
            "a cute high school girl with soft gentle eyes and an eager warm smile, visiting an optical biophysics and laser manipulation laboratory.",
            "a friendly female laser physicist with kind smiling eyes pointing at an inverted microscope and optical tweezers beam path on a clean whiteboard.",
            "both characters smiling in wonder looking at microscopic polystyrene beads trapped by infrared laser light moving in nanometer steps on a monitor.",
            "both characters smiling peacefully and happily side by side with soft, kind eyes and natural sweet smiles in gentle sunlit optical physics laboratory.",
        ),
        "ep58-deep-sea-hydrothermal-vent-origin-of-life-geochemistry": _koma.__func__(
            "a cute high school girl with soft gentle eyes and a curious warm smile, visiting a deep-sea hydrothermal vent and geochemistry laboratory.",
            "a smiling female marine geochemist with kind eyes showing a porous mineral hydrothermal chimney sample and deep-sea submarine photos on a desk.",
            "both characters smiling cheerfully observing microscopic mineral chambers mimicking prebiotic cellular membranes under a microscope.",
            "both characters smiling peacefully and warmly side by side with soft, kind eyes and sweet gentle smiles in bright sunny earth science laboratory.",
        ),
        "ep59-random-walk-brownian-motion-stochastic-calculus": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a mathematics notebook, visiting a stochastic analysis and probability theory seminar room.",
            "a kind female mathematician with gentle smiling eyes explaining Brownian motion curves and Ito's calculus formula on a clean blackboard.",
            "both characters smiling excitedly examining colorful simulated random walk particle paths and diffusion curves on a laptop screen.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit mathematical sciences seminar room.",
        ),
        "ep60-wilson-cloud-chamber-positron-particle-physics": _koma.__func__(
            "a cute high school girl with soft gentle eyes and an eager warm smile, visiting a radiation and particle physics detection laboratory.",
            "a friendly female particle physicist with kind smiling eyes demonstrating a Peltier diffusion cloud chamber filled with illuminated alcohol mist on a table.",
            "both characters smiling in wonder watching delicate white cosmic ray vapor tracks streak across the illuminated dark cloud chamber.",
            "both characters smiling peacefully and happily side by side with soft, kind eyes and natural sweet smiles in gentle sunlit physics laboratory.",
        ),
        "ep61-gravitational-lensing-dark-matter-astrophysics": _koma.__func__(
            "a cute high school girl with soft gentle eyes and an eager warm smile, visiting an astrophysics and gravitational lens research observatory.",
            "a friendly female astrophysicist with kind smiling eyes explaining general relativity spacetime curvature and Einstein rings on a clear whiteboard.",
            "both characters smiling in wonder looking at colorful cosmic Einstein rings and dark matter gravity potential maps on a wide monitor.",
            "both characters smiling peacefully and happily side by side with soft, kind eyes and natural sweet smiles in gentle sunlit astronomy seminar room.",
        ),
        "ep62-supercritical-fluid-green-chemistry-materials": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a chemistry notebook, visiting a high-pressure thermodynamics research laboratory.",
            "a smiling female chemical engineer with kind eyes demonstrating a thick sapphire-window high pressure cell with supercritical CO2 on a table.",
            "both characters smiling cheerfully observing the meniscus line disappear as milky critical opalescence glows inside the illuminated pressure chamber.",
            "both characters smiling peacefully and warmly side by side with soft, kind eyes and sweet gentle smiles in bright sunny chemistry laboratory.",
        ),
        "ep63-epigenetics-dna-methylation-chromatin-biology": _koma.__func__(
            "a cute high school girl with soft gentle eyes and a curious warm smile, visiting an epigenetics and molecular genomics laboratory.",
            "a kind female epigeneticist with gentle smiling eyes explaining histone tail modifications and DNA methylation tags on an illuminated whiteboard.",
            "both characters smiling excitedly examining colorful chromatin landscape maps and DNA methylation peaks on a high-resolution display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit molecular biology seminar room.",
        ),
        "ep64-metrology-optical-lattice-clock-space-time": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a physics notebook, visiting an optical lattice clock and quantum metrology laboratory.",
            "a smiling female quantum metrologist with kind eyes pointing at a stainless vacuum chamber with intersecting optical lattice laser beams on an optical table.",
            "both characters smiling cheerfully looking at a real-time 18-digit atomic frequency readout and gravitational time dilation graph on a monitor.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit quantum physics laboratory.",
        ),
        "ep65-dna-computing-molecular-automata-biomath": _koma.__func__(
            "a cute high school girl with soft gentle eyes and a curious warm smile, visiting a biomolecular computing and DNA nanotechnology laboratory.",
            "a kind female biomathematician with gentle smiling eyes demonstrating a DNA strand displacement cascade and molecular logic gate model on a glass board.",
            "both characters smiling excitedly observing a glowing test tube carrying billions of DNA computing molecules solving a graph traversal problem.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in bright modern bioinformatics laboratory.",
        ),
        "ep66-paleomagnetism-geomagnetic-reversal-chiba-period": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a geology field notebook, visiting a paleomagnetism and earth science laboratory.",
            "a smiling female geophysicist with kind eyes demonstrating a SQUID magnetometer and sedimentary rock core samples from Chibanian strata on a clean desk.",
            "both characters smiling cheerfully examining a Matuyama-Brunhes geomagnetic polarity reversal curve plotted across geological depth on a display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit earth planetary science laboratory.",
        ),
        "ep67-metal-organic-frameworks-porous-materials": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a chemistry notebook, visiting a porous coordination polymers and MOF laboratory.",
            "a kind female chemist with gentle smiling eyes holding a small glass vial of sparkling crystalline MOF powder and pointing at a molecular 3D lattice cage model on a table.",
            "both characters smiling cheerfully looking at a gas adsorption isotherm graph showing massive surface area on a clean computer monitor.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit materials chemistry laboratory.",
        ),
        "ep68-cryosphere-ice-albedo-feedback-climate": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a weather and earth science notebook, visiting a polar oceanography and climate laboratory.",
            "a smiling female climate scientist with kind eyes demonstrating an optical albedo radiometer and polar sea ice satellite maps on a clean whiteboard.",
            "both characters smiling cheerfully looking at an interactive ice-albedo positive feedback energy balance simulation on a wide display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in bright polar earth science seminar room.",
        ),
        "ep69-prime-numbers-bounded-gaps-analytic-number-theory": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a mathematics sketchbook, visiting an analytic number theory and arithmetic research room.",
            "a kind female number theorist with gentle smiling eyes writing Green-Tao arithmetic progressions and bounded prime gap formulas on a clean blackboard.",
            "both characters smiling cheerfully examining a beautiful colorful sieve of Eratosthenes and prime gap distribution chart on a wooden desk.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit mathematics library seminar room.",
        ),
        "ep70-graph-isomorphism-complexity-quasipolynomial": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a computer science notebook, visiting a computational complexity and graph theory laboratory.",
            "a kind female computer scientist with gentle smiling eyes drawing two topologically equivalent networks with rearranged colored vertices on a clean whiteboard.",
            "both characters smiling cheerfully looking at a Babai quasipolynomial time algorithm decision tree and permutation group chart on a display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit theoretical computer science room.",
        ),
        "ep71-quantum-dots-nanocrystals-colloidal-chemistry": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a chemistry notebook, visiting a nanomaterials chemistry and quantum dots laboratory.",
            "a smiling female inorganic chemist with kind eyes holding a rack of glass vials with quantum dot colloidal solutions glowing in rainbow colors under UV light.",
            "both characters smiling excitedly examining a Schrödinger particle-in-a-box quantum confinement energy level diagram on a clear monitor.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in bright chemistry laboratory.",
        ),
        "ep72-finite-field-cryptography-elliptic-curves-security": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a mathematics notebook, visiting an algebraic geometry and cryptography seminar room.",
            "a kind female number theorist with gentle smiling eyes drawing an elliptic curve graph with chord and tangent group addition rules on a clean blackboard.",
            "both characters smiling cheerfully looking at a finite field Fp discrete point scatter plot and ECDLP security key exchange diagram on a display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit mathematics seminar room.",
        ),
        "ep73-quantum-sensing-diamond-nv-center": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a biophysics notebook, visiting a quantum optics and diamond magnetometry laboratory.",
            "a smiling female quantum physicist with kind eyes pointing at an optically detected magnetic resonance setup and green laser beam on an optical table.",
            "both characters smiling cheerfully looking at an NV center single-spin resonance dip spectrum and live cell thermal imaging map on a monitor.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in bright quantum biophysics laboratory.",
        ),
        "ep74-atmospheric-photochemistry-ozone-hole-catalysis": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding an environmental science notebook, visiting an atmospheric photochemistry laboratory.",
            "a kind female atmospheric chemist with gentle smiling eyes explaining chlorine radical catalytic ozone destruction cycles on a clean whiteboard.",
            "both characters smiling cheerfully looking at satellite total ozone mapping false-color polar projection maps showing atmospheric recovery on a display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in bright sunlit atmospheric chemistry room.",
        ),
        "ep75-genetic-programming-symbolic-regression-evolution": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a coding notebook, visiting an evolutionary computation and machine learning laboratory.",
            "a smiling female computer scientist with kind eyes showing an evolving parse tree structure of mathematical formulas and cross-over operations on a whiteboard.",
            "both characters smiling excitedly watching a symbolic regression algorithm discover Newton's gravitational formula from raw experimental data on a monitor.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in modern computer science laboratory.",
        ),
        "ep76-superconductivity-josephson-junction-squid": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a physics notebook, visiting a low-temperature quantum physics and superconductivity laboratory.",
            "a kind female physicist with gentle smiling eyes holding a microchip with superconducting Josephson junctions near a liquid helium dewar.",
            "both characters smiling cheerfully looking at a real-time SQUID magnetometer quantum interference magnetic flux readout on a computer display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit cryogenic physics laboratory.",
        ),
        "ep77-single-cell-rna-seq-droplet-cell-atlas": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a biology notebook, visiting a single-cell genomics and bioinformatics laboratory.",
            "a smiling female bioinformatician with kind eyes pointing at a microfluidic chip generating microscopic aqueous droplets with cellular barcodes.",
            "both characters smiling excitedly examining a colorful UMAP single-cell transcriptomic gene expression cluster map on a wide monitor.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in modern bioinformatics research room.",
        ),
        "ep78-pseudorandom-functions-ggm-tree-cryptography": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a mathematics notebook, visiting a computational cryptography and theoretical informatics room.",
            "a kind female cryptographer with gentle smiling eyes drawing a branching Goldreich-Goldwasser-Micali GGM binary tree with seed expansions on a clean blackboard.",
            "both characters smiling cheerfully examining a cryptographic pseudorandom bit sequence distribution and security reduction proof chart on a desk.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in bright sunlit mathematics seminar room.",
        ),
        "ep79-metamaterials-transformation-optics-invisibility": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a physics notebook, visiting an advanced metamaterials and transformation optics laboratory.",
            "a smiling female optical physicist with kind eyes pointing at a cylindrical metamaterial cloaking structure with split-ring resonators on a test bench.",
            "both characters smiling cheerfully observing microwave transmission fields curving smoothly around a central object without shadow on a monitor.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in bright optics laboratory.",
        ),
        "ep80-ribozyme-rna-world-origin-of-life": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a molecular biology notebook, visiting an RNA biochemistry and chemical evolution laboratory.",
            "a kind female RNA biochemist with gentle smiling eyes demonstrating a self-splicing ribozyme catalytic cleavage reaction in a small vial on a clean desk.",
            "both characters smiling excitedly examining a 3D folded hammerhead ribozyme molecular structure and RNA world evolutionary timeline on a screen.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit biochemistry laboratory.",
        ),
        "ep81-poincare-conjecture-ricci-flow-geometric-surgery": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a differential geometry sketchbook, visiting a geometric analysis and Riemannian manifolds seminar room.",
            "a smiling female mathematician with kind eyes sketching a 3D manifold Ricci flow smoothing and neckpinch surgical topology transition on a blackboard.",
            "both characters smiling cheerfully looking at a colorful computer visualization of a 3-sphere geometric surgery evolution on a display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit mathematics research library.",
        ),
        "ep82-quantum-hall-effect-topology-metrology": _koma.__func__(
            "a cute high school girl with soft gentle eyes holding a physics notebook, preparing an interactive science festival booth in a university hall.",
            "a smiling female physicist with kind eyes helping the girl set up a hands-on rolling ball quantized staircase model demonstrating Hall plateau resistance.",
            "both characters smiling cheerfully observing excited festival visitors and students testing the interactive quantum Hall resistance demo.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in brightly decorated festival hall.",
        ),
        "ep83-convolutional-neural-networks-visual-cortex-ai": _koma.__func__(
            "two high school girl rivals with determined expressions standing at computer desks during an AI image recognition hackathon in a computer lab.",
            "a kind female AI researcher with gentle smiling eyes showing both girls how biological visual cortex receptive fields inspire convolutional filter kernels on a whiteboard.",
            "both rival girls smiling cheerfully and giving each other a supportive high-five as their combined hybrid CNN model achieves record accuracy on screen.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in modern computer science laboratory.",
        ),
        "ep84-polynomial-time-primality-aks-algorithm-number-theory": _koma.__func__(
            "a cute high school girl looking down at her marked mathematics notebook with an uneasy expression in a quiet algebra seminar room.",
            "a gentle female number theorist with kind smiling eyes comforting her and writing a simple polynomial identity (x-a)^n on a clean blackboard.",
            "the high school girl smiling with renewed confidence and shining eyes as she grasps the elegant deterministic polynomial-time primality test on a wooden desk.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit mathematics library.",
        ),
        "ep85-optogenetics-neural-circuits-light-control": _koma.__func__(
            "a cute high school girl acting as a student teacher with a gentle smile, explaining neural circuits to an eager younger junior high student in a biology lab.",
            "a smiling female neuroscientist with kind eyes helping demonstrate an optical fiber laser illumination setup and green algae eyespot channelrhodopsin on a desk.",
            "both characters smiling excitedly watching a glowing neuron model light up under a blue LED pulse as the younger student points in understanding.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit molecular neuroscience room.",
        ),
        "ep86-radiocarbon-dating-accelerator-mass-spectrometry": _koma.__func__(
            "a cute high school girl holding an antique wooden box fragment with a curious detective-like expression in a geology laboratory.",
            "a smiling female geochemist with kind eyes pointing at a large shiny accelerator mass spectrometer AMS vacuum tube and carbon-14 decay curve on a whiteboard.",
            "both characters smiling cheerfully looking at a calibrated calendar year peak on an IntCal20 radiocarbon age distribution graph on a monitor.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in bright earth science laboratory.",
        ),
        "ep87-differential-privacy-laplace-mechanism-cryptography": _koma.__func__(
            "a cute high school girl preparing an interactive school festival math booth with posters and a laptop in a brightly decorated university hall.",
            "a kind female computer scientist with gentle smiling eyes demonstrating a Laplace noise distribution curve and private data histogram on a screen.",
            "both characters smiling cheerfully observing excited festival visitors querying the privacy-preserving survey algorithm without revealing personal secrets.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in brightly lit festival seminar hall.",
        ),
        "ep88-cosmic-microwave-background-big-bang-radiometry": _koma.__func__(
            "two high school girl rivals standing with determined expressions at an outdoor radio astronomy horn antenna observation deck.",
            "a kind female radio astronomer with gentle smiling eyes demonstrating a Dicke radiometer and black-body microwave spectrum on a portable screen.",
            "both rival girls smiling cheerfully and giving each other a supportive high-five as their joint antenna data plots a clean 2.7 Kelvin Planck radiation curve.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit radio observatory.",
        ),
        "ep89-quantum-computing-shors-algorithm-number-theory": _koma.__func__(
            "a cute high school girl looking down at an overwhelming algebra notebook with a discouraged expression in a quiet mathematics seminar room.",
            "a kind female quantum computer scientist with gentle smiling eyes comforting her and drawing quantum Fourier transform wave interference patterns on a blackboard.",
            "the high school girl smiling with renewed confidence and shining eyes as she understands how quantum phase estimation finds periodic factors.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit mathematics research library.",
        ),
        "ep90-crispr-base-editing-precision-genome-medicine": _koma.__func__(
            "a cute high school girl acting as a student mentor with a gentle smile, explaining molecular biology to an eager junior high visitor in a laboratory.",
            "a smiling female molecular geneticist with kind eyes holding a colorful DNA double-helix model with a pencil-and-eraser base editor tool.",
            "both characters smiling excitedly watching a digital molecular animation showing a single cytidine base cleanly converting to thymine without breaking the DNA backbone.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in bright sunlit genetics laboratory.",
        ),
        "ep91-quantum-entanglement-bells-theorem-nonlocality": _koma.__func__(
            "a cute high school girl with a determined investigative expression examining an unexpected photon polarization coincidence counter in a dark optical physics lab.",
            "a kind female quantum physicist with gentle smiling eyes explaining Bell inequality violation and spooky action at a distance on a clean whiteboard.",
            "both characters smiling cheerfully looking at a real-time data curve breaking the classical limit of 2 and reaching 2.82 on a display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in bright modern quantum optics laboratory.",
        ),
        "ep92-monte-carlo-tree-search-alphago-game-math": _koma.__func__(
            "a cute high school girl setting up an interactive AI game tournament booth with wooden Go boards and laptops in a colorful school festival hall.",
            "a smiling female computer scientist with kind eyes showing an expanding Monte Carlo search tree and UCB1 bandit formula on a whiteboard.",
            "both characters smiling cheerfully observing excited festival visitors playing against the fast probabilistic tree search AI without freezing.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit festival hall.",
        ),
        "ep93-orbital-forcing-milankovitch-cycles-paleoclimate": _koma.__func__(
            "a cute high school girl and a rival student debating intensely over deep-sea sediment core climate graphs in an earth science laboratory.",
            "a smiling female paleoclimatologist with gentle eyes pointing at orbital eccentricity, obliquity, and precession cycle models on a blackboard.",
            "both students smiling excitedly discovering the 100,000-year and 41,000-year spectral peak resonance in marine isotope records on a screen.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit geology laboratory.",
        ),
        "ep94-public-key-rsa-cryptography-modular-arithmetic": _koma.__func__(
            "a cute high school girl sitting at a desk with a troubled look over clock arithmetic and prime factorization math problems.",
            "a kind female mathematician with smiling eyes holding an open brass padlock and sketching modular exponentiation on a whiteboard.",
            "both characters smiling cheerfully watching a clean Python demonstration of RSA public-key encryption and decryption succeed on a laptop.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in modern bright math laboratory.",
        ),
        "ep95-super-resolution-microscopy-sted-nanoscopy": _koma.__func__(
            "a cute high school girl mentoring a puzzled junior student in front of a blurry conventional fluorescence optical microscope.",
            "a smiling female optical physicist with gentle eyes explaining the donut-shaped STED depletion laser and breaking Abbe diffraction limit on a whiteboard.",
            "both students smiling with bright eyes watching nanoscale cellular tubulin filaments resolve crisply under 20-nanometer super-resolution imaging.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in bright optics laboratory.",
        ),
        "ep96-shannon-entropy-information-theory-coding": _koma.__func__(
            "a cute high school girl looking puzzled at a server rack error monitor showing uncompressed noisy data files in a computer lab.",
            "a smiling female computer scientist with gentle eyes drawing binary decision trees and Shannon entropy formula H equals negative sum p log p on a whiteboard.",
            "both characters smiling cheerfully looking at a cleanly balanced Huffman coding tree compressing file sizes on a laptop screen.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in modern bright computer laboratory.",
        ),
        "ep97-quantum-grovers-algorithm-amplitude-amplification": _koma.__func__(
            "a cute high school girl setting up an interactive festival booth with mysterious wooden search boxes and playing cards in a school hall.",
            "a smiling female quantum physicist with gentle eyes showing quantum state vectors and amplitude inversion reflection on a clean blackboard.",
            "both characters smiling excitedly watching a glowing visual demonstration showing the target probability amplitude peak rising above the average wave.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit physics laboratory.",
        ),
        "ep98-allosteric-regulation-hemoglobin-cooperativity-structural-biology": _koma.__func__(
            "a cute high school girl holding a biochemistry binder, visiting a structural biology and macromolecular laboratory with a curious warm smile.",
            "a kind female structural biologist with gentle smiling eyes demonstrating hemoglobin allosteric transition and subunit rotation on a clean whiteboard.",
            "both characters smiling cheerfully looking at a colorful computer display showing sigmoidal oxygen binding curve and tetramer structural model.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit biochemistry seminar room.",
        ),
        "ep99-game-theory-nash-equilibrium-fixed-point-theorem": _koma.__func__(
            "a cute high school girl looking down at a complex matrix game payoff table with a discouraged expression in a quiet mathematics seminar room.",
            "a smiling female mathematician with gentle kind eyes stirring a cup of coffee and sketching a continuous mapping fixed point theorem on a clean whiteboard.",
            "both characters smiling cheerfully watching a colorful computer game theory simulation converging to a stable Nash equilibrium point on a screen.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit mathematics library.",
        ),
        "ep100-accelerating-universe-dark-energy-type-ia-supernovae": _koma.__func__(
            "a cute high school girl acting as a student astronomy teacher, smiling gently as she shows a shiny telescope to curious young students in a classroom.",
            "a smiling female astrophysicist with kind gentle eyes demonstrating expanding balloon universe model and Type Ia supernova standard candles on a whiteboard.",
            "both characters smiling excitedly watching a glowing cosmic expansion distance-velocity curve plot accelerating upward into dark energy on a laptop monitor.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles on an astronomical observatory rooftop at golden sunset.",
        ),
        "ep101-dna-double-helix-x-ray-diffraction-molecular-crystallography": _koma.__func__(
            "a cute high school girl pointing an investigative red laser beam at a helical spring coil in a dim optical physics lab.",
            "a smiling female crystallographer with kind gentle eyes showing Rosalind Franklin famous Photo 51 X-pattern diffraction and Bessel functions on a whiteboard.",
            "both characters smiling cheerfully observing a colorful 3D molecular computer graphic model of the double-stranded DNA helix on a display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit molecular biophysics laboratory.",
        ),
        "ep102-shortest-path-dijkstra-a-star-graph-algorithms": _koma.__func__(
            "a cute high school girl setting up a colorful maze game booth with LED display boards in a busy school festival hall.",
            "a smiling female computer scientist with kind gentle eyes explaining Dijkstra graph tree search and A-star heuristic distance on a clean whiteboard.",
            "both characters smiling cheerfully watching illuminated LED path finding lights race through the maze straight to the goal on a large display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit festival hall.",
        ),
        "ep103-scanning-probe-stm-afm-atomic-manipulation": _koma.__func__(
            "a cute high school girl holding an experimental physics binder, visiting an ultra-high vacuum scanning probe microscopy laboratory with a curious warm smile.",
            "a kind female nanotechnology physicist with gentle smiling eyes explaining quantum tunneling current and piezo scanner motion on a clean whiteboard.",
            "both characters smiling cheerfully looking at a colorful computer display showing individual atomic surface corrugations of a hexagonal crystal lattice.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit nanophysics seminar room.",
        ),
        "ep104-evolutionary-game-theory-hawk-dove-cooperation-math": _koma.__func__(
            "a cute high school girl looking down at an evolutionary population simulation error log with a discouraged expression in a biology computer lab.",
            "a kind female theoretical biologist with gentle smiling eyes showing hawk-dove payoff matrix and Tit-for-Tat cooperation strategy on a clean whiteboard.",
            "both characters smiling cheerfully watching colorful agent population graph curves reach a stable cooperative ESS equilibrium on a monitor.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit biomathematics seminar room.",
        ),
        "ep105-stimulated-emission-laser-ruby-quantum-optics": _koma.__func__(
            "a cute high school girl acting as a student physics teacher, smiling gently as she explains flashlight beam divergence to an eager junior student in a physics lab.",
            "a smiling female laser physicist with kind gentle eyes demonstrating stimulated emission population inversion and ruby laser crystal cavity on a clean whiteboard.",
            "both characters smiling excitedly watching a brilliant crimson red ruby laser beam shoot straight across optical mirrors without scattering on an optical bench.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit quantum optics laboratory.",
        ),
        "ep106-chaos-butterfly-effect-strange-attractor-lorenz-math": _koma.__func__(
            "a cute high school girl looking puzzled at two diverging weather forecast simulation graphs with a tiny 0.0001 degree discrepancy on a computer monitor.",
            "a smiling female meteorologist with kind gentle eyes demonstrating double pendulum chaotic motion and Lorenz attractor differential equations on a clean whiteboard.",
            "both characters smiling cheerfully observing a glowing 3D computer graphics visualization of the butterfly-shaped strange attractor looping infinitely on a display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in bright geophysical fluid dynamics laboratory.",
        ),
        "ep107-green-fluorescent-protein-gfp-molecular-tagging-biochemistry": _koma.__func__(
            "a cute high school girl setting up an interactive bio-imaging booth with glowing jellyfish posters and fluorescence microscopes in a school hall.",
            "a smiling female biochemist with kind gentle eyes holding an eleven-stranded beta-barrel GFP cylinder molecular model on a clean lab desk.",
            "both characters smiling excitedly watching living cellular microscopy video of glowing green fluorescent proteins migrating inside dividing cells on a monitor.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit biochemistry laboratory.",
        ),
        "ep108-bcs-theory-superconductivity-cooper-pairs": _koma.__func__(
            "a cute high school girl holding an experimental physics notebook, visiting a low-temperature superconductivity laboratory with a curious warm smile.",
            "a smiling female solid-state physicist with kind gentle eyes demonstrating crystal lattice phononic vibrations and paired Cooper electrons on a clean whiteboard.",
            "both characters smiling cheerfully looking at a colorful computer display showing zero electrical resistance drop and floating Meissner magnetic levitation.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit low-temperature physics seminar room.",
        ),
        "ep109-pagerank-random-walk-markov-chain-web-search-math": _koma.__func__(
            "a cute high school girl looking down at an exploited library search algorithm code with a discouraged expression in a mathematics computer room.",
            "a smiling female computer scientist with kind gentle eyes demonstrating random surfer Markov chains and Perron-Frobenius transition matrices on a clean whiteboard.",
            "both characters smiling cheerfully watching a clean graph iteration plot converge to high-ranking trustworthy nodes on a large computer display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit mathematical informatics seminar room.",
        ),
        "ep110-sanger-dna-sequencing-dideoxy-chain-termination-genomics": _koma.__func__(
            "a cute high school girl acting as a student science teacher, smiling gently as she shows colorful DNA double-helix models to curious students in a classroom.",
            "a smiling female molecular geneticist with kind gentle eyes demonstrating dideoxy chain termination and four-color fluorescent peaks on a clean whiteboard.",
            "both characters smiling excitedly watching a glowing four-color DNA electropherogram trace out A, T, G, C letter sequences clearly on a computer monitor.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit molecular biology laboratory.",
        ),
        "ep111-memristor-neuromorphic-computing-analog-ai": _koma.__func__(
            "a cute high school girl looking puzzled at an overheated power supply error monitor in a computer science server room.",
            "a smiling female neuro-hardware engineer with kind gentle eyes demonstrating memristor crossbar array circuits and Ohm's law vector matrix multiplication on a clean whiteboard.",
            "both characters smiling cheerfully looking at a colorful computer display showing ultra-low-power brain-inspired neural network analog computing in real time.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit neuromorphic electronics seminar room.",
        ),
        "ep112-topological-insulator-quantum-spin-hall-effect-condensed-matter": _koma.__func__(
            "a cute high school girl setting up an interactive low-heat electronics booth with colorful ribbon models and toy cars in a school festival hall.",
            "a smiling female condensed matter physicist with kind gentle eyes demonstrating bulk-edge correspondence and Mobius strip topology on a clean whiteboard.",
            "both characters smiling excitedly watching glowing electron spin-up and spin-down wavepackets glide effortlessly along crystal edges without scattering on a display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit physics laboratory.",
        ),
        "ep113-molecular-machines-nanomotors-rotaxane-supramolecular-chemistry": _koma.__func__(
            "a cute high school girl holding a chemistry contest binder, visiting a supramolecular robotics laboratory with a curious warm smile.",
            "a kind female organic chemist with gentle smiling eyes demonstrating light-driven unidirectional molecular rotor rotation and rotaxane rings on a clean whiteboard.",
            "both characters smiling cheerfully looking at a colorful 3D molecular computer graphics animation showing a Feringa motor rotating smoothly 360 degrees on a monitor.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles in sunlit supramolecular chemistry laboratory.",
        ),
        "ep114-black-scholes-merton-option-pricing-stochastic-calculus": _koma.__func__(
            "a cute high school girl looking down at a fluctuating stock price random walk graph with a discouraged expression in a quiet mathematics seminar room.",
            "a smiling female mathematician with kind gentle eyes demonstrating Ito's lemma and risk-neutral portfolio hedging on a clean whiteboard.",
            "both characters smiling cheerfully watching a clean mathematical option pricing curve match market equilibrium data perfectly on a computer display.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit financial mathematics seminar room.",
        ),
        "ep115-cosmic-inflation-scalar-field-vacuum-energy-big-bang": _koma.__func__(
            "a cute high school girl acting as a student astronomy teacher, smiling gently as she shows an expanding universe balloon to curious children in a classroom.",
            "a smiling female astrophysicist with kind gentle eyes demonstrating scalar field potential false vacuum energy and exponential cosmic inflation on a clean whiteboard.",
            "both characters smiling excitedly watching a glowing 3D cosmic expansion simulation solve the horizon and flatness problems on a laptop monitor.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and natural sweet smiles on an astronomical observatory rooftop at golden sunset.",
        ),
        "ep116-social-physics-opinion-dynamics-bounded-confidence-consensus": _koma.__func__(
            "a cute high school girl looking puzzled at two polarized split opinion survey charts on a computer science laboratory monitor.",
            "a smiling female statistical physicist with kind gentle eyes demonstrating bounded confidence agent interactions and bridging thresholds on a clean whiteboard.",
            "both characters smiling cheerfully watching an agent-based opinion simulation converge smoothly into a harmonious unified consensus on a large screen.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes and sweet gentle smiles in sunlit computational social science laboratory.",
        ),
        "ep117-optogenetics-channelrhodopsin-neural-circuits": _koma.__func__(
            "a cute high school girl looking curious and excited at a culture flask of microalgae and neural circuit diagrams at a school festival booth table.",
            "a smiling female neurophysiologist with kind gentle eyes demonstrating blue light stimulation of channelrhodopsin proteins on a luminous transparent board.",
            "both characters smiling delightfully testing an interactive optogenetic circuit demonstration model glowing with gentle blue laser illumination.",
            "both characters smiling warmly and happily side by side with soft, kind eyes, relaxed eyelids and sweet gentle smiles at the bustling science festival booth.",
        ),
        "ep118-metamaterials-negative-index-refraction-invisibility-cloak": _koma.__func__(
            "a cute high school girl in physical science club observing split-ring resonator arrays and microwave waveguides in a physics laboratory.",
            "a smiling female applied physicist with kind gentle eyes explaining negative refraction index and electromagnetic field transformation on a clean board.",
            "both characters smiling cheerfully observing microwave transmission measurements bending smoothly around a cloaked object on an oscilloscope.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes, relaxed eyelids and sweet gentle smiles in sunlit applied physics laboratory.",
        ),
        "ep119-perovskite-solar-cells-halide-photovoltaics-energy": _koma.__func__(
            "a cute high school girl looking troubled at a cloudy opaque chemical thin-film glass substrate in an applied chemistry cleanroom.",
            "a smiling female materials chemist with kind gentle eyes demonstrating antisolvent dripping technique and rapid perovskite crystallization under bright illumination.",
            "both characters smiling happily as a gleaming mirror-smooth dark perovskite solar cell generates high electrical current on a digital multimeter.",
            "both characters smiling warmly and proudly side by side with soft, kind eyes, relaxed eyelids and sweet gentle smiles in bright advanced materials laboratory.",
        ),
        "ep120-stochastic-resonance-noise-signal-physics": _koma.__func__(
            "a cute high school girl teaching a junior student looking puzzled at faint noisy waveforms on an oscilloscope screen in a physics laboratory.",
            "a smiling female physicist with kind gentle eyes demonstrating stochastic resonance and noise-induced threshold transitions on a clean whiteboard.",
            "both characters smiling delightfully as adding optimized white noise makes a hidden periodic signal emerge vividly and clearly on the oscilloscope.",
            "both characters smiling warmly and encouragingly side by side with soft, kind eyes, relaxed eyelids and sweet gentle smiles in sunlit physics laboratory.",
        ),
        "ep121-crispr-base-editing-dna-single-nucleotide-chemistry": (
            "Vertical four-panel comic strip, Japanese yonkoma manga layout, exactly 4 rectangular panels stacked vertically from top to bottom with clean white borders separating the 4 panels, full color Japanese anime art style. "
            "Top panel 1: a cute Japanese high school girl in laboratory coat inspecting potted tomato seedlings with a magnifying glass in a bright botany greenhouse, beautiful anime eyes, neat gentle eyebrows, warm sweet smile. "
            "Second panel 2: a smiling female chemical biologist with kind gentle eyes and neatly drawn natural eyebrows demonstrating a 3D molecular model of DNA base pairs on a clear transparent board. "
            "Third panel 3: both female characters smiling happily together holding a thriving green tomato plant with bright red ripe tomatoes in the sunlit greenhouse, flawless facial anatomy, charming gentle eyes. "
            "Bottom panel 4: two friendly female characters standing side by side smiling sweetly with beautiful big expressive anime eyes, finely detailed round pupils and iris, soft relaxed eyelids, neat delicate thin eyebrows, and warm sweet smiles in greenhouse. "
            "Masterpiece anime 4-panel comic strip, exactly 4 distinct vertical panels, clean panel division, rich deep colors, high contrast, crisp lines, completely pure illustration, beautiful detailed anime eyes with clear pupils and iris, soft relaxed eyelids, natural warm friendly smiles, sweet gentle expressions, NO speech bubbles, NO text, NO words, NO letters, NO Japanese characters, NO sound effects."
        ),
        "ep122-astrobiology-hydrothermal-vent-serpentinization-origin-of-life": _koma.__func__(
            "a cute high school girl looking fascinated at a deep-sea hydrothermal vent rock specimen and ocean planet globe in an earth science classroom.",
            "a smiling female planetary scientist with kind gentle eyes explaining serpentinization energy and proton gradients on a luminous transparent board.",
            "both characters smiling cheerfully demonstrating an illuminated glass aquarium diorama of an alkaline hydrothermal chimney with glowing chemical gradients.",
            "both characters smiling warmly and proudly side by side with soft, kind eyes, relaxed eyelids and sweet gentle smiles at the bustling science open campus booth.",
        ),
        "ep123-asymmetric-catalysis-chiral-binap-molecular-symmetry": _koma.__func__(
            "a cute high school girl in chemistry club examining chiral molecular models and crystal flasks in a chemical laboratory.",
            "a smiling female organic chemist with kind gentle eyes demonstrating BINAP ligand geometry and enantioselective hydrogenation on a clean board.",
            "both characters smiling joyfully as a chiral HPLC monitor displays a single sharp enantiomeric peak with over 99 percent enantiomeric excess.",
            "both characters smiling warmly and friendly side by side with soft, kind eyes, relaxed eyelids and sweet gentle smiles in sunlit organic synthesis laboratory.",
        ),
        "ep124-cosmic-microwave-background-anisotropy-big-bang-echo": _koma.__func__(
            "a cute high school girl in astronomy club looking troubled at noisy raw microwave telescope receiver data on a laboratory monitor.",
            "a smiling female astrophysicist with kind gentle eyes demonstrating 2.7 Kelvin blackbody radiation and differential sky temperature mapping on a whiteboard.",
            "both characters smiling excitedly as an all-sky cosmic microwave background temperature anisotropy map emerges vividly on the screen.",
            "both characters smiling warmly and proudly side by side with soft, kind eyes, relaxed eyelids and sweet gentle smiles in sunlit astrophysics observatory.",
        ),
        "ep125-quantum-teleportation-entanglement-photon-qubit-transfer": _koma.__func__(
            "a cute high school girl teaching curious junior students using polarization filters and quantum entanglement state cards in a laboratory.",
            "a smiling female quantum information scientist with kind gentle eyes explaining Bell state measurement and qubit state transfer on a transparent glass board.",
            "both characters smiling delightfully as an entangled photon quantum teleportation circuit successfully transfers polarization qubits without physical transport.",
            "both characters smiling warmly and encouragingly side by side with soft, kind eyes, relaxed eyelids and sweet gentle smiles in sunlit quantum optics laboratory.",
        ),
        "ep126-cellular-automata-game-of-life-complex-systems": _koma.__func__(
            "a cute Japanese high school girl looking excited at colorful Conway Game of Life dot patterns on a large interactive touch monitor in a computer laboratory, neat delicate eyebrows, beautiful clear anime eyes.",
            "a smiling female complexity scientist with kind gentle eyes and neatly drawn eyebrows explaining cellular automata rules and edge of chaos dynamics on a clean whiteboard.",
            "both female characters smiling joyfully as dynamic gliders and oscillating patterns propagate across a luminous digital grid display.",
            "both characters smiling warmly and happily side by side with soft, kind eyes, relaxed eyelids, neat delicate thin eyebrows, and sweet gentle smiles in sunlit information science laboratory.",
        ),
        "ep127-microfluidics-lab-on-a-chip-laminar-flow-biochemistry": _koma.__func__(
            "a cute Japanese high school girl in chemistry club examining a transparent PDMS microfluidic chip with hair-thin microchannels, delicate face, neat eyebrows, beautiful eyes.",
            "a smiling female biochemical engineer with kind gentle eyes and neat eyebrows demonstrating laminar flow mixing and chaotic herringbone grooves on a clean board.",
            "both female characters smiling pleasantly as colorful laminar dye streams mix instantly through microchannel loops on a lab workbench.",
            "both characters smiling warmly and friendly side by side with soft, kind eyes, relaxed eyelids, neat delicate eyebrows, and sweet gentle smiles in sunlit bioanalytical chemistry laboratory.",
        ),
        "ep128-cryo-electron-microscopy-vitrification-resolution-revolution": _koma.__func__(
            "a cute Japanese high school girl in biology club looking troubled at cloudy protein precipitation tubes in a biophysics cold room, delicate facial features, neat eyebrows.",
            "a smiling female biophysicist with kind gentle eyes and neat eyebrows demonstrating rapid vitrification plunging into liquid ethane and electron cryo-microscopy on a display.",
            "both female characters smiling delightedly as a high-resolution 3D atomic density map of a membrane protein glows clearly on a computer workstation.",
            "both characters smiling warmly and proudly side by side with soft, kind eyes, relaxed eyelids, neat delicate eyebrows, and sweet gentle smiles in bright cryo-EM laboratory.",
        ),
        "ep129-gravitational-lensing-dark-matter-einstein-ring": _koma.__func__(
            "a cute Japanese high school girl in astronomy club looking puzzled at twin identical quasar spectra and distorted arc images on an observatory monitor, neat thin eyebrows, beautiful clear anime eyes.",
            "a smiling female astrophysicist with kind gentle eyes and neatly drawn eyebrows explaining spacetime curvature, gravitational lensing, and Einstein rings on a glowing digital chalkboard.",
            "both female characters smiling joyfully as a computer simulation reveals a dark matter mass distribution map bending background galaxy light into a glowing blue ring.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes, relaxed eyelids, neat delicate eyebrows, and sweet gentle smiles in sunlit astronomical observatory.",
        ),
        "ep130-optical-tweezers-radiation-pressure-single-molecule-biophysics": _koma.__func__(
            "a cute Japanese high school girl teaching a junior student looking curious at an optical breadboard and focused laser microscope setup, delicate face, neat eyebrows, beautiful eyes.",
            "a smiling female biophysicist with kind gentle eyes and neat eyebrows demonstrating laser radiation pressure, gradient force, and microscopic trapping physics on a clean whiteboard.",
            "both female characters smiling happily observing a tiny luminous bead trapped and manipulated effortlessly by an invisible focused laser beam on the microscope screen.",
            "both characters smiling warmly and encouragingly side by side with soft, kind eyes, relaxed eyelids, neat delicate eyebrows, and sweet gentle smiles in sunlit biophysics laboratory.",
        ),
        "ep131-topological-data-analysis-persistent-homology-data-shape": _koma.__func__(
            "a cute Japanese high school girl looking fascinated at high-dimensional point cloud clusters on a large interactive workstation in a data science laboratory, neat delicate eyebrows, beautiful anime eyes.",
            "a smiling female algebraic topologist with kind gentle eyes and neat eyebrows demonstrating expanding spheres, Vietoris-Rips complexes, and persistence barcodes on a transparent glass board.",
            "both female characters smiling pleasantly as topological data analysis extracts glowing topological tunnels, loops, and geometric skeletons from complex data clouds on the screen.",
            "both characters smiling warmly and proudly side by side with soft, kind eyes, relaxed eyelids, neat delicate eyebrows, and sweet gentle smiles at the bustling science festival booth.",
        ),
        "ep132-quantum-dot-nanocrystals-quantum-confinement-display": (
            "Vertical four-panel comic strip, Japanese yonkoma manga layout, exactly 4 rectangular panels stacked vertically from top to bottom with clean white borders separating the 4 panels, full color Japanese anime art style. "
            "Top panel 1: a cute Japanese high school girl in laboratory coat examining glowing colorful quantum dot glass vials with a sweet smile, neat delicate eyebrows, clear round eyes. "
            "Second panel 2: a smiling female materials chemist with kind gentle eyes and neat eyebrows explaining size-dependent bandgap tuning on a clean transparent board in the chemistry laboratory. "
            "Third panel 3: both female characters smiling happily observing a brilliantly pure green quantum dot luminescence on a laboratory workbench. "
            "Bottom panel 4: two friendly female characters standing side by side smiling sweetly with beautiful big expressive anime eyes, finely detailed pupils, soft relaxed eyelids, neat delicate thin eyebrows, and warm sweet smiles in bright nanomaterials laboratory. "
            "Masterpiece anime 4-panel comic strip, exactly 4 distinct rectangular panels, clean panel division, rich deep colors, high contrast, crisp lines, completely pure illustration, beautiful detailed anime eyes with clear pupils, soft relaxed eyelids, natural warm friendly smiles, sweet gentle expressions, NO speech bubbles, NO text, NO words, NO letters, NO Japanese characters, NO sound effects, NO distorted characters."
        ),
        "ep133-metagenomics-environmental-dna-unseen-microbiome": _koma.__func__(
            "a cute Japanese high school girl in biology club looking troubled at blank sterile agar petri dishes in a microbiology laboratory, delicate face, neat eyebrows, gentle anime eyes.",
            "a smiling female microbial geneticist with kind gentle eyes and neat eyebrows explaining unculturable dark microbiome and environmental DNA shotgun sequencing on a glowing digital display.",
            "both female characters smiling triumphantly as bioinformatic metagenome-assembled genome contigs reconstruct a complete novel bacterial genome on a computer workstation.",
            "both characters smiling warmly and proudly side by side with soft, kind eyes, relaxed eyelids, neat delicate eyebrows, and sweet gentle smiles in sunlit molecular biology laboratory.",
        ),
        "ep134-muon-radiography-cosmic-rays-solid-earth-imaging": _koma.__func__(
            "a cute Japanese high school girl teaching curious junior students using a portable cosmic ray muon scintillator detector in an earth science laboratory, neat delicate eyebrows, clear eyes.",
            "a smiling female geophysicist with kind gentle eyes and neat eyebrows demonstrating relativistic cosmic muon penetration and volcano magma chamber radiograph on a glass board.",
            "both female characters smiling joyfully watching real-time muon detector flash counts and a high-contrast density radiographic cross-section image on a monitor.",
            "both characters smiling warmly and encouragingly side by side with soft, kind eyes, relaxed eyelids, neat delicate eyebrows, and sweet gentle smiles in sunlit geophysics observatory.",
        ),
        "ep135-majorana-fermion-topological-qubit-quantum-computing": _koma.__func__(
            "a cute Japanese high school girl looking fascinated at a gleaming cryogenic dilution refrigerator in a quantum physics laboratory, neat delicate eyebrows, beautiful anime eyes.",
            "a smiling female quantum physicist with kind gentle eyes and neat eyebrows demonstrating semiconductor nanowire zero modes and non-Abelian braiding on a luminous whiteboard.",
            "both female characters smiling joyfully as an interactive topological qubit braid simulation reveals zero-energy Majorana peaks on a computer workstation.",
            "both characters smiling warmly and proudly side by side with soft, kind eyes, relaxed eyelids, neat delicate eyebrows, and sweet gentle smiles at the bustling science festival booth.",
        ),
        "ep136-synthetic-biology-genetic-oscillator-repressilator-circuits": _koma.__func__(
            "a cute Japanese high school girl in biology club examining glowing bacterial culture tubes in a synthetic biology cleanroom, delicate face, neat eyebrows, beautiful eyes.",
            "a smiling female bioengineer with kind gentle eyes and neat eyebrows demonstrating three-gene cyclic transcriptional repression loops and limit cycle equations on a transparent glass board.",
            "both female characters smiling triumphantly watching synchronized periodic green fluorescent protein pulses pulsing rhythmically under a timelapse fluorescence microscope.",
            "both characters smiling warmly and friendly side by side with soft, kind eyes, relaxed eyelids, neat delicate eyebrows, and sweet gentle smiles in sunlit molecular biology laboratory.",
        ),
        "ep137-astrochemistry-interstellar-dust-molecular-clouds-origin-of-water": _koma.__func__(
            "a cute Japanese high school girl looking troubled at messy radio telescope spectral line charts in an astronomy laboratory, delicate features, neat eyebrows.",
            "a smiling female astrochemist with kind gentle eyes and neat eyebrows explaining interstellar ice grain mantle reactions and quantum tunneling on a digital display.",
            "both female characters smiling excitedly as an ultra-high vacuum cryogenic chamber infrared spectrum matches pure organic molecule emission peaks on an ALMA radio spectrum.",
            "both characters smiling warmly and proudly side by side with soft, kind eyes, relaxed eyelids, neat delicate eyebrows, and sweet gentle smiles in sunlit astrophysics observatory.",
        ),
        "ep138-synchrotron-radiation-undulator-relativistic-optics": _koma.__func__(
            "a cute Japanese high school girl teaching curious junior students using a miniature undulator magnet array model in a physics laboratory, neat delicate eyebrows, clear round eyes.",
            "a smiling female accelerator physicist with kind gentle eyes and neat eyebrows explaining relativistic beaming and Lorentz contracted magnetic periods on a clean whiteboard.",
            "both female characters smiling delightedly observing an intense coherent synchrotron X-ray beam spot diffracting on a fluorescence screen.",
            "both characters smiling warmly and encouragingly side by side with soft, kind eyes, relaxed eyelids, neat delicate eyebrows, and sweet gentle smiles in sunlit synchrotron facility laboratory.",
        ),
        "ep139-chaos-control-ogy-method-nonlinear-stabilization": _koma.__func__(
            "a cute Japanese high school girl looking puzzled at erratic chaotic trajectory curves of a smart transport robot on an engineering workstation, neat delicate eyebrows, clear eyes.",
            "a smiling female systems engineer with kind gentle eyes and neat eyebrows demonstrating unstable periodic orbits and OGY feedback control formulas on a transparent glass board.",
            "both female characters smiling happily watching the smart robot recover perfectly smooth stable periodic motion via minute microsecond pulse adjustments.",
            "both characters smiling warmly and peacefully side by side with soft, kind eyes, relaxed eyelids, neat delicate eyebrows, and sweet gentle smiles in sunlit intelligent robotics laboratory.",
        ),
        "ep140-bioorthogonal-chemistry-in-vivo-copper-free-click": _koma.__func__(
            "a cute Japanese high school girl in chemistry club examining glowing azide-labeled cell culture flasks in a chemical biology laboratory, delicate facial features, neat eyebrows.",
            "a smiling female chemical biologist with kind gentle eyes and neat eyebrows explaining strained cyclooctyne click chemistry and copper-free bioconjugation on a glowing digital display.",
            "both female characters smiling joyfully watching living cells light up with vibrant emerald green fluorescence after instant bioorthogonal click labeling under a microscope.",
            "both characters smiling warmly and proudly side by side with soft, kind eyes, relaxed eyelids, neat delicate eyebrows, and sweet gentle smiles at the bustling science festival booth.",
        ),
    }

    def generate_english_image_prompt(
        self,
        work: Dict[str, Any],
        story_body: str = "",
        episode_title: str = "",
    ) -> str:
        """
        Returns a scene-accurate English 4-panel comic strip prompt for FLUX.2 [klein] 9B.
        Uses curated 4-koma prompts when available, or queries the active LLM if online.
        """
        wid = work.get("id", "")
        if wid in self.CURATED_EPISODE_IMAGE_PROMPTS:
            curated = self.CURATED_EPISODE_IMAGE_PROMPTS[wid]
            logger.info(f"[Curated FLUX.2 4-Panel Prompt] Using 4-panel manga prompt for '{wid}': {curated[:110]}...")
            return curated

        # Fast check if any LLM host is online before attempting chat call
        conn = self.check_connection()
        if not conn.get("online"):
            logger.info(f"LLM servers are currently offline; using structured 4-panel prompt for '{wid}'.")
            return self._koma(
                f"a high school girl arriving at a university science department exploring {wid.replace('-', ' ')} with curiosity.",
                "the girl meets a warmly smiling female researcher in a modern laboratory.",
                f"both smiling in wonder as they examine the core scientific phenomenon of {wid.replace('-', ' ')} on the workbench.",
                "both characters smiling joyfully together side by side under the evening sky, looking toward the future.",
            )

        char_context = self._build_character_context(work)
        story_excerpt = story_body[:500] if story_body else work.get("summary", "")

        prompt = f"""You are an expert Japanese manga and light novel art director.
Based on the following Japanese science novel episode (structured into 4 scenes: 起承転結), write a single, vivid **English image generation prompt** for FLUX.2 to render a **vertical four-panel comic strip (Yonkoma manga layout: 4 vertically stacked rectangular panels with clean white borders separating the panels)** in full color anime art style.

[Episode Info]
- Title: {episode_title or work.get('title', '')}
- University Lab Setting: {work.get('faculty', '')}
- Science/Math/Informatics Theme: {work.get('theme', '')}
- Summary: {work.get('summary', '')}
- Characters:
{char_context}

[Story Excerpt]
{story_excerpt}

[Rules for Output]
1. Output ONLY the raw English prompt paragraph. Do NOT include markdown formatting, quotes, or Japanese text.
2. Structure the prompt into 4 vertically stacked panels corresponding to the story's 起承転結:
   - Start with: "Vertical four-panel comic strip, Japanese yonkoma manga layout, 4 rectangular panels stacked vertically from top to bottom with clean white borders separating the panels, full color Japanese anime art style."
   - Top panel 1 (Introduction / 起): The high school girl visiting the university campus or lab with curiosity.
   - Second panel 2 (Development / 承): The girl meets the female mentor researcher and engages in interactive experiment or demonstration.
   - Third panel 3 (Climax / 転): Both smiling in wonder at the breathtaking visual scientific or mathematical phenomenon.
   - Bottom panel 4 (Resolution / 結): Both characters smiling joyfully together looking toward their future under the evening sky.
3. NEVER mention speech bubbles, words, text, letters, book covers, titles, winking, or dialogue.
4. End with: "Masterpiece anime comic strip, exactly 4 distinct rectangular panels stacked vertically, clean panel division, rich deep colors, high contrast, crisp lines, completely pure illustration, beautiful detailed anime eyes with clear round pupils and iris, neat delicate thin eyebrows, soft relaxed eyelids, natural warm sweet smiles, NO speech bubbles, NO text, NO words, NO letters, NO Japanese characters, NO sound effects."
"""
        try:
            logger.info(f"[Director: {self.director_model}] Generating English 4-panel manga prompt for FLUX.2...")
            raw_en = self.call_ollama_chat(
                model=self.director_model,
                messages=[
                    {
                        "role": "system",
                        "content": "You are a professional prompt engineer for FLUX.2 vertical 4-panel manga comic strips. Output ONLY the English prompt text. Never include speech bubbles, text, letters, or writing.",
                    },
                    {"role": "user", "content": prompt},
                ],
                temperature=0.6,
                num_predict=220,
                num_ctx=8192,
                timeout=120,
                max_retries=1,
                keep_alive=0,
            )
            cleaned_en = self._clean_llm_output(raw_en).strip(" \"'`\n")
            cleaned_en = re.sub(r"^(?:Prompt|English Prompt)\s*[:：]\s*", "", cleaned_en, flags=re.IGNORECASE).strip()
            cleaned_en = " ".join(cleaned_en.splitlines()).strip()
            cleaned_en = re.sub(r"\b(?:speech bubble|dialogue bubble|text|words|letters|kanji)\b", "clean visual", cleaned_en, flags=re.IGNORECASE)
            if len(cleaned_en) >= 40 and "four-panel" in cleaned_en.lower():
                logger.info(f"  -> Generated English 4-panel prompt: {cleaned_en[:120]}...")
                return cleaned_en
        except Exception as e:
            logger.warning(f"Failed to generate English 4-panel prompt via LLM ({e}), using fallback.")

        return self._koma(
            f"a high school girl arriving at a university science department exploring {wid.replace('-', ' ')} with curiosity.",
            "the girl meets a warmly smiling female researcher in a modern laboratory.",
            f"both smiling in wonder as they examine the core scientific phenomenon of {wid.replace('-', ' ')} on the workbench.",
            "both characters smiling joyfully together side by side under the evening sky, looking toward the future.",
        )

    def generate_illustration(
        self,
        work: Dict[str, Any],
        output_image_path: Path,
        story_body: str = "",
        episode_title: str = "",
        custom_english_prompt: Optional[str] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> Tuple[Optional[Path], str]:
        """
        Generates a vertical 768x1536 4-panel comic strip (Yonkoma manga layout for 起承転結)
        using Draw Things HTTP API (`http://kenomac-mini:7860/sdapi/v1/txt2img`, model `flux_2_klein_4b_i8x.ckpt` distilled).
        Returns (saved_image_path_or_None, english_prompt_used).
        """
        dt_conn = self.check_draw_things_connection()
        if not dt_conn.get("online"):
            logger.warning(
                f"Draw Things HTTP API server ({self.draw_things_host}) is not reachable: {dt_conn.get('error')}. Skipping image generation."
            )
            return None, ""

        cached_en = getattr(self, "_cached_en_prompts", {}).get(work.get("id", ""), "")
        if custom_english_prompt and custom_english_prompt.strip():
            en_prompt = custom_english_prompt.strip()
        elif cached_en:
            en_prompt = cached_en
        else:
            if progress_callback:
                progress_callback(f"構成作家 ({self.director_model}) が小説本文から英語の4コマ漫画プロンプトを作成中...")
            en_prompt = self.generate_english_image_prompt(
                work=work,
                story_body=story_body,
                episode_title=episode_title,
            )

        dt_model = dt_conn.get("model", "flux_2_klein_4b_i8x.ckpt")
        if progress_callback:
            progress_callback(f"Draw Things ({self.draw_things_host}) で4コマ漫画風の縦長挿絵を生成中 ({dt_model})...")
        logger.info(f"[Draw Things: {self.draw_things_host} ({dt_model})] Generating 768x1536 4-panel manga illustration...")

        url = f"{self.draw_things_host}/sdapi/v1/txt2img"
        payload = {
            "prompt": wordless_prompt(en_prompt),
            "negative_prompt": (
                "speech bubble, dialogue bubble, speech balloon, text, words, letters, kanji, chinese characters, japanese text, english text, typography, title, "
                "font, calligraphy, signage, label, poster text, book text, fake letters, gibberish, runes, symbols, alphabet, numbers, subtitles, captions, "
                "deformed eyes, misaligned eyes, crossed eyes, bad eyes, poorly drawn eyes, unnatural eyes, asymmetric eyes, blank eyes, missing pupil, distorted pupils, weird gaze, scary eyes, creepy eyes, wide open unblinking eyes, staring eyes, intense glare, crazy eyes, yandere, psycho expression, creepy smile, forced grin, scary face, uncanny valley, harsh facial shadows, bad face, deformed face, disfigured face, "
                "book cover, watermark, signature, logo, caption, writing, chalk equations, "
                "blurry panels, merged frames, chaotic layout, irregular frame borders, "
                "sad, frowning, serious face, stern expression, solemn, expressionless, angry, worried, crying, gloomy face, "
                "overexposed, washed out, faded, blown-out highlights, whiteout, low contrast, dark, gloomy, hat, cap, helmet"
            ),
            "model": os.getenv("DRAW_THINGS_MODEL", "flux_2_klein_4b_i8x.ckpt"),
            "width": 768,
            "height": 1536,
            "steps": 4,
            "guidance_scale": 1.0,
            "sampler": "DDIM Trailing",
            "shift": 3,
        }
        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            start_t = time.time()
            with urllib.request.urlopen(req, timeout=900) as res:
                body = json.loads(res.read().decode("utf-8", errors="ignore"))
                images = body.get("images", [])
                if images and images[0]:
                    b64_str = re.sub(r"^data:image/[^;]+;base64,", "", images[0])
                    img_bytes = base64.b64decode(b64_str)
                    output_image_path.parent.mkdir(parents=True, exist_ok=True)
                    output_image_path.write_bytes(img_bytes)
                    elapsed = time.time() - start_t
                    logger.info(
                        f"[Draw Things Complete] Saved 4-panel manga illustration to {output_image_path} "
                        f"({len(img_bytes)} bytes in {elapsed:.1f}s)"
                    )
                    return output_image_path, en_prompt
                else:
                    logger.warning("Draw Things returned empty images list.")
        except Exception as e:
            logger.error(f"Draw Things image generation failed: {e}")

        return None, en_prompt

    def generate_new_catalog_themes(
        self,
        existing_catalog: List[Dict[str, Any]],
        count: int = 3,
    ) -> List[Dict[str, Any]]:
        """
        Uses `qwen3.5:9b` (Director) with Ollama JSON Schema constrained decoding (1 item per call + retries)
        to reliably design new episode entries for `data/science_catalog.json`.
        """
        patterns = [
            "パターン1：日常の謎・トラブル解決（名探偵型）",
            "パターン3：文化祭・オープンキャンパスの出展バトル（お祭り・エンタメ型）",
            "パターン4：ライバル・天敵との衝突と共闘（ライバル対決型）",
            "パターン5：落ちこぼれ・挫折からの大逆転（リベンジ・覚醒型）",
            "パターン8：後輩指導・ミニ先生体験の奮闘（ミニ先生体験型）",
        ]
        item_schema = {
            "type": "object",
            "properties": {
                "slug": {"type": "string"},
                "title": {"type": "string"},
                "faculty": {"type": "string"},
                "protagonist": {"type": "string"},
                "mentor": {"type": "string"},
                "theme": {"type": "string"},
                "modern_tech": {"type": "string"},
                "summary": {"type": "string"},
                "crossref_queries": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "label": {"type": "string"},
                            "query": {"type": "string"},
                        },
                        "required": ["label", "query"],
                    },
                },
            },
            "required": ["slug", "title", "faculty", "protagonist", "mentor", "theme", "modern_tech", "summary", "crossref_queries"],
        }

        base_ep_num = max([w.get("episode_num", 0) for w in existing_catalog], default=0)
        existing_ids = {w.get("id", "") for w in existing_catalog}
        generated: List[Dict[str, Any]] = []

        for idx in range(count):
            ep_n = base_ep_num + idx + 1
            assigned_pattern = patterns[(ep_n - 1) % len(patterns)]
            recent_list = (existing_catalog + generated)[-20:]
            existing_titles = "\n".join([f"- {w.get('id')}: {w.get('title')} ({w.get('theme')})" for w in recent_list])

            prompt = f"""あなたは『放課後サイエンス・キャンパス』の構成作家です。
既存のエピソードと重複しない、新しい魅力的な科学・数学・情報学・教職キャリアのライトノベル企画を **1話分（第{ep_n}話）** 作成し、JSONオブジェクトで出力してください。

【既存エピソード（重複厳禁）】
{existing_titles}

【今回の指定条件】
1. 物語の構成パターンは必ず **{assigned_pattern}** とし、`summary` にその展開を具体的に盛り込むこと。
2. 数学・情報学・物理・化学・生物・地学・工学・薬学・農学・教職課程（数学・情報・理科の先生になる道）から、直近と異なる新鮮な専門分野を選ぶこと。
3. `slug` は英小文字とハイフンのみ（例: `topological-photonics-laser-cavity`）。
4. `crossref_queries` には、Crossref APIで確実にヒットする実在の有名な英語論文（Nature, Science, PRL, PNAS, Cell, JACS等）の著者名・英語キーワード・雑誌名・年を3件指定すること。"""

            for attempt in range(1, 4):
                try:
                    logger.info(f"[Director: {self.director_model}] Designing new catalog theme {idx + 1}/{count} (ep#{ep_n}, attempt {attempt})...")
                    raw_json = self.call_ollama_chat(
                        model=self.director_model,
                        messages=[
                            {"role": "system", "content": "Output a single valid JSON object matching the schema."},
                            {"role": "user", "content": prompt},
                        ],
                        temperature=0.72,
                        num_predict=1400,
                        num_ctx=8192,
                        response_format=item_schema,
                    )
                    item = json.loads(self._clean_llm_output(raw_json), strict=False)
                    if isinstance(item, dict) and item.get("title") and item.get("theme"):
                        slug = re.sub(r"[^a-z0-9-]+", "-", str(item.get("slug", "science-campus")).lower()).strip("-")
                        slug = re.sub(r"^ep\d+-", "", slug) or "science-campus"
                        raw_id = f"ep{ep_n:02d}-{slug}"
                        if raw_id in existing_ids:
                            raw_id = f"{raw_id}-{int(time.time()) % 1000}"
                        existing_ids.add(raw_id)
                        queries = [
                            q for q in (item.get("crossref_queries") or [])
                            if isinstance(q, dict) and q.get("label") and q.get("query")
                        ][:3]
                        if not queries:
                            queries = [{"label": item["theme"], "query": "Jumper Hassabis AlphaFold Nature 2021"}]
                        clean_item = {
                            "id": raw_id,
                            "episode_num": ep_n,
                            "title": str(item["title"]).strip(),
                            "faculty": str(item.get("faculty") or "理学部・数理科学科").strip(),
                            "protagonist": str(item.get("protagonist") or "星野 結菜（高校2年生・科学部）").strip(),
                            "mentor": str(item.get("mentor") or "白石 凛（大学院修士2年・教職課程履修）").strip(),
                            "theme": str(item["theme"]).strip(),
                            "modern_tech": str(item.get("modern_tech") or item["theme"]).strip(),
                            "summary": str(item.get("summary") or item["theme"]).strip(),
                            "crossref_queries": queries,
                        }
                        generated.append(clean_item)
                        logger.info(f"  -> Designed ep#{ep_n}: {raw_id} | {clean_item['title']}")
                        break
                except Exception as e:
                    logger.warning(f"Theme design attempt {attempt} for ep#{ep_n} failed: {e}")
                    time.sleep(2)

        return generated

    def generate_complete_episode(
        self,
        work: Dict[str, Any],
        custom_plot_override: Optional[str] = None,
        custom_instruction: str = "",
        progress_callback: Optional[Callable[[str], None]] = None,
        preferred_node: Optional[str] = None,
    ) -> Tuple[str, str, List[str], str]:
        """
        Runs the full Collaborative Dual-LLM Pipeline, alternating between Primary (`rtx5060lp:11434`)
        and Secondary (`sff7020:1234`) per episode with automatic failover:
        1) Pre-fetches 3 DOI-verified scientific papers via Crossref REST API.
        2) Creates the 4-scene plot blueprint (or uses custom_plot_override).
        3) Writes the Science Column & University/Teacher Career Guide + English illustration prompt.
        4) Writes the emotional, sensory-rich light novel prose.
        5) Assembles the publication-ready Markdown with YAML frontmatter and verified DOI links.
        Returns: (full_markdown, episode_title, short_refs, plot_blueprint)
        """
        self.select_alternating_host_for_work(work=work, preferred_node=preferred_node)

        if progress_callback:
            progress_callback("Crossref API から実在する査読付き科学論文（DOI）を検索・検証中...")
        verified_papers = self.fetch_verified_references_for_work(work)

        if custom_plot_override and custom_plot_override.strip():
            plot_blueprint = custom_plot_override.strip()
            logger.info("Using user-edited custom plot blueprint.")
        else:
            if progress_callback:
                progress_callback(f"構成作家 ({self.director_model}) がプロットと章構成を作成中...")
            plot_blueprint = self.generate_plot_with_director(
                work=work,
                verified_papers=verified_papers,
                custom_instruction=custom_instruction,
            )

        if progress_callback:
            progress_callback(f"構成作家 ({self.director_model}) が最新科学コラム＆大学・教職ガイドを執筆中...")
        guide_body = self.generate_science_guide_with_director(
            work=work,
            episode_title=work.get("title", "放課後サイエンス・キャンパス"),
            verified_papers=verified_papers,
        )

        if not hasattr(self, "_cached_en_prompts"):
            self._cached_en_prompts = {}
        self._cached_en_prompts[work.get("id", "")] = self.generate_english_image_prompt(
            work=work,
            story_body=plot_blueprint,
            episode_title=work.get("title", "放課後サイエンス・キャンパス"),
        )

        story_body, episode_title = self.generate_prose_with_writer(
            work=work,
            plot_blueprint=plot_blueprint,
            verified_papers=verified_papers,
            progress_callback=progress_callback,
        )

        ref_lines = []
        short_refs = []
        for idx, p in enumerate(verified_papers, start=1):
            ref_lines.append(f"{idx}. {p['citation_markdown']}")
            short_refs.append(p["short_ref"])
        references_block = "\n".join(ref_lines)

        full_markdown = self.assemble_markdown(
            work=work,
            episode_title=episode_title,
            story_body=story_body,
            guide_body=guide_body,
            references_block=references_block,
        )

        active_node = self.last_used_node or self._node_name_for_host(self.ollama_host)
        logger.info(
            f"[Dual-LLM Complete] '{episode_title}' | Node: {active_node} ({self.ollama_host}) | "
            f"Total chars: {len(full_markdown)} (Novel body: {len(story_body)} chars)"
        )
        return full_markdown, episode_title, short_refs, plot_blueprint

    def assemble_markdown(
        self,
        work: Dict[str, Any],
        episode_title: str,
        story_body: str,
        guide_body: str,
        references_block: str,
    ) -> str:
        clean_title = re.sub(r"^【第\s*\d+\s*話】\s*", "", episode_title).strip()
        safe_title = clean_title.replace('"', '\\"')
        faculty = work.get("faculty", "理学部")
        theme = work.get("theme", "最先端科学")
        protag = work.get("protagonist", "女子高校生")
        mentor = work.get("mentor", "大学院生")

        return f"""---
title: "{safe_title}"
categories: ["理系女子サイエンス小説", "大学研究室ガイド"]
tags: ["理系女子", "ライトノベル", "最新科学", "数学・情報・教職", "{faculty.split('・')[0]}"]
---

> **📖 『放課後サイエンス・キャンパス』**
> - **舞台となる研究室**: {faculty}
> - **今回の科学テーマ**: {theme}
> - **登場人物**: {protag} ／ {mentor}

{story_body}

---

### 🔬 【理系女子のためのやさしい最新科学コラム＆大学研究室ガイド】

{guide_body}

---

### 📚 【引用・参考文献（Verified Scientific References）】

{references_block}
"""
