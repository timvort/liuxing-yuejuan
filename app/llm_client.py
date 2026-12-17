# -*- coding: utf-8 -*-
"""
llm_client.py — 本地大模型接入（骨架已可用）

目标（分步推进，本期先打通「接入能力」）：
1. ✅ 配置本地模型服务地址（OpenAI 兼容接口：Ollama / vLLM / LM Studio / 各类本地推理服务）
2. ✅ 连接检测 + 简单对话
3. 后续扩展：
   - 主观题批改（给模型发答题图片 + 题目 + 评分标准 → 建议分数）
   - 班级学情分析（给模型发成绩统计 → 生成分析报告）

OpenAI 兼容接口约定：
    base_url = http://<host>:<port>/v1
    GET  {base}/models           列出模型
    POST {base}/chat/completions  对话
    POST {base}/chat/completions  多模态（内容里带 image_url，需要模型支持视觉）
"""
import os
import base64
import ctypes
import json
import time
import requests


class LocalLLMError(Exception):
    pass


# ---------------- API 密钥 DPAPI 加密（v1.25.7，参考物理自动阅卷） ----------------
# 落盘形如 "dpapi:Base64密文"，绑定当前 Windows 用户，无需密码、无第三方依赖。
_ENC_PREFIX = "dpapi:"
_KEY_ENTROPY = "流星阅卷"


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint),
                ("pbData", ctypes.POINTER(ctypes.c_char))]


def dpapi_protect(plain, entropy=_KEY_ENTROPY):
    """明文 → "dpapi:..."；加密失败抛异常（调用方自行兜底）。"""
    data = plain.encode("utf-8")
    ent = entropy.encode("utf-8")
    bin_ = _DATA_BLOB(len(data), ctypes.cast(
        ctypes.create_string_buffer(data), ctypes.POINTER(ctypes.c_char)))
    ent_ = _DATA_BLOB(len(ent), ctypes.cast(
        ctypes.create_string_buffer(ent), ctypes.POINTER(ctypes.c_char)))
    out = _DATA_BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(bin_), None, ctypes.byref(ent_), None, None, 0,
            ctypes.byref(out)):
        raise ctypes.WinError()
    raw = ctypes.string_at(out.pbData, out.cbData)
    ctypes.windll.kernel32.LocalFree(out.pbData)
    return _ENC_PREFIX + base64.b64encode(raw).decode("ascii")


def dpapi_unprotect(enc_text, entropy=_KEY_ENTROPY):
    """"dpapi:..." → 明文；换机/换用户解不开时抛异常。"""
    raw = base64.b64decode(enc_text[len(_ENC_PREFIX):])
    ent = entropy.encode("utf-8")
    bin_ = _DATA_BLOB(len(raw), ctypes.cast(
        ctypes.create_string_buffer(raw), ctypes.POINTER(ctypes.c_char)))
    ent_ = _DATA_BLOB(len(ent), ctypes.cast(
        ctypes.create_string_buffer(ent), ctypes.POINTER(ctypes.c_char)))
    out = _DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(bin_), None, ctypes.byref(ent_), None, None, 0,
            ctypes.byref(out)):
        raise ctypes.WinError()
    plain = ctypes.string_at(out.pbData, out.cbData)
    ctypes.windll.kernel32.LocalFree(out.pbData)
    return plain.decode("utf-8")


def resolve_api_key(key):
    """配置里的 api_key → 明文（兼容明文与 dpapi: 两种存法）。"""
    key = (key or "").strip()
    if key.startswith(_ENC_PREFIX):
        try:
            return dpapi_unprotect(key)
        except Exception:
            return ""
    return key


class LocalLLM:
    """大模型客户端（OpenAI 兼容；本地 Ollama / 网络服务均可，v1.25.7）。"""

    def __init__(self, cfg=None):
        cfg = cfg or {}
        self.enabled = bool(cfg.get("enabled", False))
        self.base_url = (cfg.get("base_url") or "").rstrip("/")
        self.model = cfg.get("model") or ""
        self.api_key = resolve_api_key(cfg.get("api_key")) or "EMPTY"
        self.timeout = cfg.get("timeout", 120)
        self.temperature = cfg.get("temperature", 0.2)
        self.max_tokens = cfg.get("max_tokens", 2048)
        # v1.27.9：thinking="disabled" 时对支持思考的模型（GLM-4.6v 等）
        # 关闭思考过程——2026-10-29 实测批改单请求 60s→14s（completion
        # 2576→552）。默认不关（保持各家默认行为）。
        self._thinking_disabled = (cfg.get("thinking") == "disabled")
        self._headers = {"Authorization": f"Bearer {self.api_key}"}
        # 备用接口（v1.25.7，参考物理自动阅卷）：主接口限流/过载时自动切换
        self._backup = None
        if cfg.get("backup_enabled") and (cfg.get("backup_base_url") or "").strip():
            self._backup = {
                "url": cfg["backup_base_url"].rstrip("/"),
                "model": (cfg.get("backup_model") or "").strip() or self.model,
                "key": resolve_api_key(cfg.get("backup_api_key")) or "EMPTY",
            }
        # v1.25.15：最近一次调用的服务名与 token 用量（调用方读取用于日志）
        self.last_target = cfg.get("primary_name") or "主接口"
        self.last_usage = {}
        self._backup_name = cfg.get("backup_name") or "备用接口"

    # ---------------- 连接 ----------------
    def check_connection(self):
        """检测服务是否可用，返回 (ok, 信息)。"""
        if not self.base_url:
            return False, "未配置 base_url"
        try:
            r = requests.get(f"{self.base_url}/models",
                             headers=self._headers, timeout=15)
            if r.status_code == 200:
                data = r.json()
                models = [m.get("id") for m in data.get("data", [])]
                return True, f"连接成功，可用模型：{models[:10]}"
            return False, f"HTTP {r.status_code}: {r.text[:200]}"
        except Exception as e:
            return False, f"连接失败：{e}"

    def list_models(self):
        """拉服务端模型清单（v1.27.10），返回 (ok, [模型id]) 或 (False, 错误文本)。
        设置页「拉取模型列表」用——按账号真实可调的模型名填下拉框
        （智谱等按模型计费的资源包，下拉里看到的就是余额能烧的那批）。"""
        if not self.base_url:
            return False, "未配置 base_url"
        try:
            r = requests.get(f"{self.base_url}/models",
                             headers=self._headers, timeout=15)
            if r.status_code != 200:
                return False, f"HTTP {r.status_code}: {r.text[:200]}"
            ids = sorted(m.get("id") for m in r.json().get("data", [])
                         if m.get("id"))
            return True, ids
        except Exception as e:
            return False, str(e)

    # ---------------- 对话 ----------------
    def chat(self, messages, temperature=None, max_tokens=None):
        """
        messages: [{"role": "user"/"system"/"assistant", "content": str}]
        返回回复文本。
        """
        if not self.enabled:
            raise LocalLLMError("智能阅主观题未启用（config.json 里 llm.enabled = true）")
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature if temperature is not None else self.temperature,
            "max_tokens": max_tokens if max_tokens is not None else self.max_tokens,
            "stream": False,
        }
        # 免费网络模型限流常见（HTTP 429「访问量过大」、高峰期也可能返回
        # 200+空内容）+ 网络抖动（连接超时/重置）：主接口内重试 3 次，
        # 耗尽后若有备用接口自动切换（v1.25.7/1.25.15）。
        targets = [{"url": self.base_url, "model": self.model,
                    "key": self.api_key, "name": self.last_target}]
        if self._backup:
            targets.append({"url": self._backup["url"],
                            "model": self._backup["model"],
                            "key": self._backup["key"],
                            "name": self._backup_name})
        last_err = None
        for ti, t in enumerate(targets):
            # v1.27.9：key 解不开/为空的接口直接跳过——换机后 DPAPI 解密
            # 失败的备用接口此前仍会被尝试（EMPTY key 必败），既浪费时间
            # 又用备用错误覆盖主接口错误，排障反被误导
            if not t["key"] or t["key"] == "EMPTY":
                if ti < len(targets) - 1:
                    continue                # 还有下一个接口，跳过本接口
                if last_err:
                    raise LocalLLMError(last_err)
            headers = {"Authorization": f"Bearer {t['key']}"}
            body_t = {**body, "model": t["model"]}
            # LongCat 等推理模型：关闭思考过程省 token（v1.25.17 实测
            # 批改质量相当、单张 8372→3865）。仅对 longcat 域名生效，
            # 不影响其他家的请求体。
            if "longcat" in t["url"]:
                body_t["thinking"] = {"type": "disabled"}
            elif self._thinking_disabled:
                body_t["thinking"] = {"type": "disabled"}
            for attempt in range(3):
                try:
                    r = requests.post(
                        f"{t['url']}/chat/completions", headers=headers,
                        json=body_t,
                        timeout=self.timeout)
                except Exception as e:
                    last_err = f"请求失败：{e}"
                    if attempt < 2:
                        time.sleep(1.5 * (attempt + 1))
                        continue
                    break                   # 本接口网络不通 → 尝试下一接口
                if r.status_code == 429 and attempt < 2:
                    # v1.27.9：免费档限流（1305「该模型当前访问量过大」）实测
                    # 是几秒到几十秒的突发窗口，旧退避 2s/5s 骑不过去，3 连败
                    # 后切备用/报错 → 上层拆单重试把请求量翻倍，恶性循环。
                    # 改 5s/15s：单请求多等 20s，换整批失败重试大幅减少。
                    time.sleep(5 + attempt * 10)
                    continue
                if r.status_code != 200:
                    # v1.30.0：恒思考模型（glm-5.3 系）不支持关思考，配了
                    # thinking=disabled 会 400（code 1210「该模型始终思考」）
                    # ——同接口去掉 thinking、改发 reasoning_effort low（同是
                    # 提速意图，智谱档位参数）重试，不让整份 LLM 配置报废
                    if (r.status_code == 400 and "1210" in r.text
                            and "thinking" in body_t):
                        body_t.pop("thinking", None)
                        body_t["reasoning_effort"] = "low"
                        continue
                    last_err = f"HTTP {r.status_code}: {r.text[:200]}"
                    if (ti < len(targets) - 1
                            and (r.status_code == 429 or r.status_code >= 500)):
                        break               # 切到备用接口
                    raise LocalLLMError(f"HTTP {r.status_code}: {r.text[:300]}")
                try:
                    data = r.json()
                    # 兼容推理模型（如 LongCat-2.5）：思考过程在
                    # message.reasoning_content，正式回答在 message.content；
                    # 预算被思考耗尽时 content 为空 → 按空回复重试
                    msg = (data.get("choices") or [{}])[0].get("message") or {}
                    text = msg.get("content") or ""
                    self.last_usage = data.get("usage") or {}
                    self.last_target = t["name"]
                except Exception:
                    raise LocalLLMError(f"返回格式异常：{r.text[:300]}")
                if (text or "").strip():
                    return text
                last_err = "模型返回空内容"
                if attempt < 2:
                    time.sleep(2 + attempt * 3)   # 空回复：稍候重试
            # 该接口重试耗尽 → 下一个接口；没有则出循环报错
        msg = "主接口与备用接口均失败"
        if last_err:
            msg += f"（最后错误：{last_err}）"
        raise LocalLLMError(msg)

    # ---------------- 图像输入 ----------------
    @staticmethod
    def _image_data_url(path):
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        ext = os.path.splitext(path)[1].lstrip(".").lower() or "png"
        return f"data:image/{ext};base64,{b64}"

    @staticmethod
    def _preprocess_image(src_path):
        """LLM 评阅前的图片预处理：复制到临时文件 → auto_crop 裁边 → shrink_image 缩放。
        原地返回临时文件路径（调用方负责清理）；预处理失败则返回原路径。
        目的：裁掉答题区截图/扫描图边缘空白与黑框，减少视觉模型 token 消耗。"""
        import tempfile
        from . import image_prep
        try:
            dst = tempfile.NamedTemporaryFile(
                suffix=".png", delete=False, prefix="llm_img_")
            dst.close()
            with open(src_path, "rb") as fsrc, open(dst.name, "wb") as fdst:
                fdst.write(fsrc.read())
            image_prep.auto_crop(dst.name)
            image_prep.shrink_image(dst.name)
            return dst.name
        except Exception:
            try:
                os.remove(dst.name)
            except Exception:
                pass
            return src_path

    def chat_with_image(self, prompt, image_path, system=None, max_tokens=None):
        """带图片的对话（需要本地模型支持视觉，如 qwen2.5-vl / llava 等）。
        发送前自动调用 _preprocess_image 裁剪空白边、缩小长边以省 token；
        原图不被修改。max_tokens：批改等长输出场景传大值防截断（v1.25.7）。"""
        img_path = self._preprocess_image(image_path)
        is_temp = img_path != image_path
        try:
            content = [
                {"type": "text", "text": prompt},
                {"type": "image_url",
                 "image_url": {"url": self._image_data_url(img_path)}},
            ]
            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": content})
            return self.chat(messages, max_tokens=max_tokens)
        finally:
            if is_temp:
                try:
                    os.remove(img_path)
                except OSError:
                    pass

    # ---------------- 主观题批改（v1.18.0 提示词参考绿宝网阅升级）----------------

    # 系统角色：资深阅卷教师、分步给分；公式列错不给该步分；看不清严禁猜测。
    GRADE_SYSTEM_PROMPT = (
        "你是资深阅卷教师，长期参与大型考试网上阅卷，熟悉分步给分的评分细则。"
        "你的任务：仔细识别图片中学生的手写作答，严格对照提供的参考答案和评分细则，"
        "给出公正、可复核的评分建议。识别不清时必须如实说明，严禁猜测给分。"
        "【重要规则】公式列错的步骤，即使最终答案数值正确，该步公式分也不给。"
    )

    @staticmethod
    def _build_grade_prompt(question, max_score, rubric):
        """用户提示：【题目】(可空)→【参考答案/评分细则】→【满分】→ 阅卷要求
        （先逐行誊写、分步给分、末行单独输出【JSON】）。"""
        lines = []
        if question and str(question).strip():
            lines.append("【题目】\n" + str(question).strip())
        lines.append("【参考答案/评分细则】\n"
                     + ((rubric or "").strip() or "（未提供，请按常规分步给分原则评判）"))
        lines.append(f"【满分】{max_score} 分")
        lines.append(
            "【阅卷要求】\n"
            "1. 先仔细识别并逐行誊写图片中学生的手写作答（保持原样；看不清的字符标注"
            "「[看不清]」，不要猜测）。\n"
            "2. 对照参考答案和评分细则逐步骤判断：公式是否正确、数据代入是否正确、"
            "运算结果是否正确、单位与结论表述是否完整，按步骤给分并汇总。\n"
            "3. 【重要】公式列错的步骤，即使最终答案数值正确，该步公式分也不给。\n"
            "4. 参考答案中用「/」隔开的多个答案为并列可选答案，学生写出其中任一即算对；"
            "但数学分数写法（如 1/2）是单个数值，不是并列答案，注意区分。\n"
            "5. 评分细则未覆盖的作答情况（不同解法、等价变形、简写跳步），"
            "不要因写法不同直接判错：对照参考答案按原理判定等价则照常给分，并在复核提示中说明。\n"
            "6. 识别不清、信息不足或无法判断时，必须明确说明，严禁猜测给分。\n"
            "7. 最后单独一行输出机器可读结果（confidence 为你对本次识别与评分的把握，"
            "0 到 1 的小数）。\n"
            "\n"
            "【输出格式】\n"
            "【学生答案誊写】\n"
            "（逐行誊写学生作答，标注不确定处）\n"
            "\n"
            "【评分结果】\n"
            "总得分：X / Y 分\n"
            "分步得分：\n"
            "1. 步骤描述 …… 得分\n"
            "扣分原因：\n"
            "- ……\n"
            "\n"
            "【复核提示】\n"
            "（指出老师需重点核对的识别点）\n"
            "\n"
            '【JSON】{"score": X, "total": Y, "confidence": C}')
        return "\n\n".join(lines)

    def grade_subjective(self, image, question, max_score, rubric):
        """批改一道主观题（智能阅主观题）。
        image: numpy BGR 数组或图片路径（路径走 chat_with_image 自动裁边预处理）。
        question: 题号/题干（essay_regions 有 problem 就用「题号+题干」，没有用题号）。
        max_score: 满分。rubric: 参考答案/评分标准文本（与评分细则合用一栏）。
        返回 {'score': float|None, 'comment': str, 'error': str|None}。"""
        prompt = self._build_grade_prompt(question, max_score, rubric)
        sys_msg = self.GRADE_SYSTEM_PROMPT
        # 誊写+分步评分+JSON 全文很长，2048 常截断丢 JSON 行 → 批改固定放宽；
        # 8192：推理模型（LongCat-2.5 等）思考过程也要占预算
        MT = 8192
        try:
            if isinstance(image, str):
                text = self.chat_with_image(prompt, image, system=sys_msg,
                                            max_tokens=MT)
            else:
                # numpy 数组：imencode 转 base64，避免临时文件 IO
                import cv2
                ok, buf = cv2.imencode(".png", image)
                if not ok:
                    return {"score": None, "comment": "", "error": "截图编码失败"}
                b64 = base64.b64encode(buf.tobytes()).decode()
                content = [
                    {"type": "text", "text": prompt},
                    {"type": "image_url",
                     "image_url": {"url": f"data:image/png;base64,{b64}"}},
                ]
                text = self.chat([
                    {"role": "system", "content": sys_msg},
                    {"role": "user", "content": content},
                ], max_tokens=MT)
        except LocalLLMError as e:
            return {"score": None, "comment": "", "error": str(e)}
        return self._parse_grade_response(text, max_score)

    # ---- 同卡多题合并批改（v1.27.0 提速：一张卡的多道主观题一次请求） ----

    GRADE_MULTI_SYSTEM_PROMPT = (
        GRADE_SYSTEM_PROMPT
        + "本次会一次性给出同一张答题卡的多道主观题，图片与题目按顺序一一对应，"
          "逐题独立评阅、互不影响，输出必须包含每一题的结果。"
    )

    @classmethod
    def _build_grade_prompt_multi(cls, items):
        """items: [{'q_text','max','rubric'}]。共用单题的阅卷要求原文，
        输出格式改为逐题分区 + 末行 JSON 数组（i=题序号，从 1 开始）。"""
        lines = [f"【本次共 {len(items)} 道题，按图片顺序对应，逐题批改】"]
        for i, it in enumerate(items, 1):
            lines.append(f"—— 第 {i} 题：{it.get('q_text') or it.get('sid') or i}"
                         f"（满分 {it.get('max')} 分）——")
            rubric = (it.get("rubric") or "").strip()
            lines.append("【参考答案/评分细则】\n"
                         + (rubric or "（未提供，请按常规分步给分原则评判）"))
        lines.append(
            "【阅卷要求】\n"
            "1. 先仔细识别并逐行誊写每张图片中学生的手写作答（保持原样；看不清的字符标注"
            "「[看不清]」，不要猜测）。\n"
            "2. 对照该题的参考答案和评分细则逐步骤判断：公式是否正确、数据代入是否正确、"
            "运算结果是否正确、单位与结论表述是否完整，按步骤给分并汇总。\n"
            "3. 【重要】公式列错的步骤，即使最终答案数值正确，该步公式分也不给。\n"
            "4. 参考答案中用「/」隔开的多个答案为并列可选答案，学生写出其中任一即算对；"
            "但数学分数写法（如 1/2）是单个数值，不是并列答案，注意区分。\n"
            "5. 评分细则未覆盖的作答情况（不同解法、等价变形、简写跳步），"
            "不要因写法不同直接判错：对照参考答案按原理判定等价则照常给分，并在复核提示中说明。\n"
            "6. 识别不清、信息不足或无法判断时，必须明确说明，严禁猜测给分。\n"
            "7. 每题单独输出一组【誊写/评分结果/复核提示】分区，最后统一输出机器可读结果。\n"
            "\n"
            "【输出格式】（N 题就输出 N 组，i 从 1 开始）\n"
            "【第1题 学生答案誊写】\n…\n"
            "【第1题 评分结果】\n总得分：X / Y 分\n分步得分：\n1. …\n"
            "【第1题 复核提示】\n…\n"
            "（第2题及以后同上）\n"
            "\n"
            '【JSON】[{"i": 1, "score": X, "total": Y, "confidence": C}, '
            '{"i": 2, "score": X, "total": Y, "confidence": C}, … 每题一项]')
        return "\n\n".join(lines)

    @staticmethod
    def _extract_json_arrays(text):
        """从混排文本里抓顶层 JSON 数组（方括号配对扫描，字符串里的 [看不清]
        之类不会误触发——扫描器跟踪字符串状态）。生成器。"""
        s = text or ""
        i, n = 0, len(s)
        while i < n:
            if s[i] != "[":
                i += 1
                continue
            depth, j, in_str, esc = 0, i, False, False
            while j < n:
                c = s[j]
                if in_str:
                    if esc:
                        esc = False
                    elif c == "\\":
                        esc = True
                    elif c == '"':
                        in_str = False
                elif c == '"':
                    in_str = True
                elif c == "[":
                    depth += 1
                elif c == "]":
                    depth -= 1
                    if depth == 0:
                        yield s[i:j + 1]
                        j += 1
                        break
                j += 1
            i = j if j > i else i + 1

    @classmethod
    def _parse_grade_multi(cls, text, items):
        """解析多题合并输出 → 与 items 对齐的 [{score, comment, error}]。
        解析顺序：```json``` 块 → 方括号配对抓 JSON 数组 → 逐对象抓取按
        "i"（缺省按出现顺序）回填。缺题/分数不合法的条目 error 非 None，
        由调用方决定是否拆单重试。"""
        import re, json
        n = len(items)
        raw_list = []
        m = re.search(r"```(?:json)?\s*(\[[\s\S]*?\])\s*```", (text or "").strip())
        if m:
            raw_list.append(m.group(1))
        raw_list.extend(cls._extract_json_arrays(text or ""))
        arr = None
        for cand in raw_list:
            try:
                o = json.loads(cand)
            except Exception:
                continue
            if isinstance(o, list) and o:
                arr = o
                break
        if arr is None:
            # 兜底：抓含 score 的 {...} 对象，按 i 或出现顺序回填
            arr = []
            for cand in cls._extract_json_objects(text or ""):
                try:
                    o = json.loads(cand)
                except Exception:
                    continue
                if isinstance(o, dict) and "score" in o:
                    arr.append(o)
        by_idx = {}
        for pos, o in enumerate(arr):
            if not isinstance(o, dict):
                continue
            idx = o.get("i")
            try:
                idx = int(idx)
            except (TypeError, ValueError):
                idx = pos + 1
            if 1 <= idx <= n and idx not in by_idx:
                by_idx[idx] = o
        out = []
        full = text or ""
        for i, it in enumerate(items, 1):
            o = by_idx.get(i)
            if o is None:
                out.append({"score": None, "comment": "",
                            "error": f"多题结果缺第 {i} 题"})
                continue
            try:
                mx = float(it.get("max"))
            except (TypeError, ValueError):
                mx = None
            raw = o.get("score")
            try:
                score = float(raw)
            except (TypeError, ValueError):
                m2 = re.search(r'-?\d+(?:\.\d+)?', str(raw) if raw is not None else "")
                if not m2:
                    out.append({"score": None, "comment": "",
                                "error": f"第 {i} 题 score 不是数字：{raw}"})
                    continue
                score = float(m2.group(0))
            if mx is not None:
                score = max(0.0, min(mx, score))
            comment = str(o.get("comment", "") or "")
            if not comment:
                # 无 comment 字段：取全文「【第i题 评分结果】」分区做评语
                m3 = re.search(
                    r'【第%s题[^\n】]*评分结果】([\s\S]*?)'
                    r'(?=【第%s题|【JSON】|$)' % (i, i + 1), full)
                if m3 and m3.group(1).strip():
                    comment = m3.group(1).strip()
                    # 去掉混进来的「复核提示」尾段（它有独立分区）
                    m4 = re.search(r'【第%s题[^\n】]*复核提示】' % i, comment)
                    if m4:
                        comment = comment[:m4.start()].strip()
            out.append({"score": round(score, 1),
                        "comment": comment[:300], "error": None})
        return out

    def chat_with_images(self, prompt, image_paths, system=None, max_tokens=None):
        """多图对话（chat_with_image 的多图版，每张图独立做裁边/缩放预处理）。
        image_paths: [路径, ...]，按顺序对应 prompt 里描述的各题。"""
        content = [{"type": "text", "text": prompt}]
        temps = []
        try:
            for p in image_paths:
                img_path = self._preprocess_image(p)
                if img_path != p:
                    temps.append(img_path)
                content.append(
                    {"type": "image_url",
                     "image_url": {"url": self._image_data_url(img_path)}})
            messages = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": content})
            return self.chat(messages, max_tokens=max_tokens)
        finally:
            for t in temps:
                try:
                    os.remove(t)
                except OSError:
                    pass

    def grade_subjective_multi(self, items):
        """同卡多道主观题一次请求批改（v1.27.0 提速）。
        items: [{'sid','path','q_text','max','rubric'}]（同一张卡）。
        返回与 items 对齐的 [{'score','comment','error'}]。整组请求失败时
        返回每项带同一 error 的列表（调用方按项拆单重试）。"""
        paths = [it["path"] for it in items]
        prompt = self._build_grade_prompt_multi(items)
        MT = 8192
        try:
            text = self.chat_with_images(prompt, paths,
                                         system=self.GRADE_MULTI_SYSTEM_PROMPT,
                                         max_tokens=MT)
        except LocalLLMError as e:
            return [{"score": None, "comment": "", "error": str(e)}
                    for _ in items]
        return self._parse_grade_multi(text, items)

    @staticmethod
    def _parse_grade_response(text, max_score):
        """解析模型输出为 {score, comment, error}。
        容错：剥离 ```json``` 代码块；正则提取 {"score":...}；夹分到 [0,max]。"""
        import re, json
        s = (text or "").strip()
        m = re.search(r'```(?:json)?\s*(\{[\s\S]*?\})\s*```', s)
        if m:
            s = m.group(1)
        obj = None
        try:
            obj = json.loads(s)
        except Exception:
            # 【JSON】行 / 前后有誊写评分文字的混排：正则抓含 "score" 的 {...}
            # （v1.18.0 扩展；非贪婪防跨到无关大括号）
            m2 = re.search(r'\{[^{}]*?"score"[\s\S]*?\}', s)
            if m2:
                try:
                    obj = json.loads(m2.group(0))
                except Exception:
                    pass
        if not isinstance(obj, dict):
            return {"score": None, "comment": "",
                    "error": f"未解析到 JSON：{(text or '')[:120]}"}
        raw = obj.get("score")
        try:
            score = float(raw)
        except (TypeError, ValueError):
            # 容错：从字符串提取数字（如 "12分" → 12）
            import re
            m = re.search(r'-?\d+(?:\.\d+)?', str(raw) if raw is not None else "")
            if not m:
                return {"score": None, "comment": str(obj.get("comment", ""))[:200],
                        "error": f"score 不是数字：{raw}"}
            try:
                score = float(m.group(0))
            except ValueError:
                return {"score": None, "comment": str(obj.get("comment", ""))[:200],
                        "error": f"score 不是数字：{raw}"}
        score = max(0.0, min(float(max_score), score))
        comment = str(obj.get("comment", "") or "")
        if not comment:
            # 新格式无 comment 字段：取【评分结果】段做评语；没有则取全文尾部
            m3 = re.search(r'【评分结果】([\s\S]*?)(?:【复核提示】|【JSON】|$)',
                           text or "")
            if m3 and m3.group(1).strip():
                comment = m3.group(1).strip()
            else:
                comment = (text or "").strip()[-200:]
        return {"score": round(score, 1),
                "comment": comment[:300], "error": None}

    def analyze_class(self, stats_text):
        """（后续实现）学情分析：把成绩统计喂给模型生成分析。"""
        prompt = (
            "你是班主任助手。根据以下班级成绩数据做学情分析："
            "指出整体水平、薄弱环节、需要重点关注的学生，给出下一步教学建议。\n\n"
            + stats_text
        )
        return self.chat([{"role": "user", "content": prompt}])

    @staticmethod
    def _kp_prompt(subject, questions, kp_names, paper_block, is_images):
        """选项→知识点映射共用提示词（文字版/整页图版共享规则与清单）。
        paper_block: 【试卷文字】或【试卷整页图片】段；is_images=True 时
        题目内容在随消息附带的整页图片里。"""
        q_lines = "\n".join(f"第{int(q)}题（正确答案：{ans}）"
                            for q, ans in questions)
        kps = "\n".join("- " + n for n in (kp_names or [])) or "-（清单为空）"
        skip = ("图片里没有的题跳过" if is_images else "题目文字里没有的题跳过")
        return (
            f"你是{subject}教研组长。下面是一份试卷的{'整页图片（含公式与图示，按序号排列）' if is_images else '选择题文字'}"
            f"和每题正确答案、本学科知识点清单。请为每道题的【每个选项】"
            f"标注对应的知识点：\n"
            f"- 正确选项：本题考查的知识点；\n"
            f"- 错误选项：学生选该项通常暴露的误区对应的知识点；\n"
            f"- 知识点必须从【知识点清单】里原样照抄，清单里实在没有的取最"
            f"接近的一条，禁止自造新名词；\n"
            f"- 只覆盖下面给出的题号，{skip}。\n\n"
            f"【题目与答案】\n{q_lines}\n\n"
            f"{paper_block}\n\n"
            f"【知识点清单】\n{kps}\n\n"
            f"只输出 JSON（不要多余文字）：\n"
            f'{{"questions":[{{"no":1,"options":[{{"letter":"A","kp":"知识点名"}},'
            f'{{"letter":"B","kp":"知识点名"}}]}}]}}')

    def map_objective_kp(self, paper_text, questions, subject, kp_names):
        """客观题选项→知识点一次性映射（v1.29.0，每卷只调一次）。
        paper_text: 老师粘贴的整卷选择题文字（题干+选项）；
        questions: [(题号, 正确答案)]；kp_names: 学科知识点名清单（候选
        约束，防自造名词污染画像库）。
        规则：正确选项=本题考查的知识点；错误选项=选该项通常暴露的误区
        知识点；知识点必须从清单原样照抄。
        返回 (ok, {"questions": [{no, options: [{letter, kp}]}]} 或 错误文本)。"""
        if not (paper_text or "").strip():
            return False, "请先把试卷文字粘贴到文本框（或点「读取 Word 试卷」）"
        if not (questions or []):
            return False, "当前学科没有客观题题号（先配好答案）"
        prompt = self._kp_prompt(
            subject, questions, kp_names,
            f"【试卷文字】\n{paper_text.strip()}", is_images=False)
        try:
            text = self.chat([{"role": "user", "content": prompt}])
        except Exception as e:
            return False, str(e)
        ok, payload = self._parse_kp_payload(text, questions)
        return (ok, self._fit_kp_names(payload, set(kp_names or []))
                if ok else payload)

    def map_objective_kp_pages(self, image_paths, questions, subject,
                               kp_names):
        """客观题选项→知识点映射·整页图版（v1.30.0，Word 试卷路线）。
        image_paths: docx→PDF 渲染出的整页 PNG（公式/图示原样可见，
        粘贴文字必丢公式的问题就此绕开）；questions/kp_names 语义同
        map_objective_kp，返回结构也一致。
        不走 _preprocess_image：整页图的裁边缩放会伤公式小字，实测
        144dpi 原尺寸可读（2026-10-30 动量定理限时练验证）。"""
        if not (image_paths or []):
            return False, "没有试卷页图（先点「读取 Word 试卷」）"
        if not (questions or []):
            return False, "当前学科没有客观题题号（先配好答案）"
        n_pages = len(image_paths)
        prompt = self._kp_prompt(
            subject, questions, kp_names,
            f"【试卷整页图片】共 {n_pages} 页（题目在前，参考答案可能在后）",
            is_images=True)
        content = [{"type": "text", "text": prompt}]
        for p in image_paths:
            content.append({"type": "image_url",
                            "image_url": {"url": self._image_data_url(p)}})
        try:
            # max_tokens 8192：恒思考模型的思考段也计入 completion，
            # 默认 2048 会被思考吃光出空内容（实测 5.3-flash 思考 541）
            text = self.chat([{"role": "user", "content": content}],
                             max_tokens=8192)
        except Exception as e:
            return False, str(e)
        ok, payload = self._parse_kp_payload(text, questions)
        return (ok, self._fit_kp_names(payload, set(kp_names or []))
                if ok else payload)

    @staticmethod
    def _fit_kp_names(payload, valid_names):
        """（共用）模型偶发不照抄：在名单名后面加「（最接近：xxx）」尾巴
        ——剥尾巴取括号里的清单名；规整不动的保留原名（老师可双击改）。
        2026-10-30 动量定理限时练实测：32 项里 2 项带此尾巴。"""
        import re
        if not valid_names:
            return payload
        for q in payload.get("questions", []):
            for o in q.get("options", []):
                kp = o.get("kp") or ""
                if kp in valid_names:
                    continue
                m = re.search(r"[（(]最接近[:：](.+?)[)）]", kp)
                if m and m.group(1).strip() in valid_names:
                    o["kp"] = m.group(1).strip()
        return payload

    def _parse_kp_payload(self, text, questions):
        """（共用）模型返回文本 → 映射结构；只认 questions 里的题号。"""
        objs = self._extract_json_objects(text)
        import json as _json
        for raw in objs:
            try:
                obj = _json.loads(raw)
            except ValueError:
                continue                  # 混排文本里的残片，跳过
            if not isinstance(obj, dict):
                continue
            qs = obj.get("questions")
            if isinstance(qs, list) and qs:
                want = {int(q): str(ans) for q, ans in questions}
                out = []
                for item in qs:
                    try:
                        no = int(item.get("no"))
                    except (TypeError, ValueError):
                        continue
                    if no not in want:
                        continue
                    opts = []
                    for o in (item.get("options") or []):
                        letter = str(o.get("letter", "")).strip().upper()[:1]
                        kp = str(o.get("kp", "")).strip()
                        if letter and kp:
                            opts.append({"letter": letter, "kp": kp})
                    if opts:
                        out.append({"no": no, "options": opts})
                if out:
                    return True, {"questions": out}
                return False, "模型返回里没有可用的题目映射，请重试或手填"
        return False, "模型没返回 JSON，请重试"

    # ---------------- 学情画像：维度打分（v1.23.0 新增，不动 grade_subjective） ----------------

    DIM_SYSTEM_PROMPT = (
        "你是资深阅卷教师兼学情分析员。你的任务：看学生的手写作答与评分情况，"
        "按给定的评价维度清单逐项打 1~5 分（1=很差、2=较差、3=一般、4=良好、"
        "5=优秀），用于生成学情画像。打分依据是作答里能观察到的具体错因，"
        "不确定的维度给 3 分并不要在评语里猜测。"
    )

    @staticmethod
    def _build_dimensions_prompt(question, subject, rubric, dimensions):
        """用户提示：【科目】→【题目】→【参考答案】→【维度清单】→ 打分规则
        （错因对应维度示例 + 末行单独输出【JSON】）。"""
        dim_lines = "\n".join(
            f"{i}. {d}" for i, d in enumerate(dimensions, 1))
        rubric_txt = (rubric or "").strip() or "（未提供，按常规评判）"
        return (
            f"【科目】{subject or '未指定'}\n\n"
            f"【题目】\n{question or '（未提供题面）'}\n\n"
            f"【参考答案/评分细则】\n{rubric_txt}\n\n"
            f"【维度清单】（共 {len(dimensions)} 项，names 照抄清单原文）\n"
            f"{dim_lines}\n\n"
            "【打分规则】\n"
            "1. 每个维度打 1~5 分：1=很差、2=较差、3=一般、4=良好、5=优秀。\n"
            "2. 按作答的具体错因对应维度，例如：公式字母/概念写错→记忆能力低；"
            "公式列对但中间算错→计算能力低；答非所问→审题能力低；"
            "题意理解偏差→理解/阅读理解低；表述混乱→表达能力低。\n"
            "3. 该科不涉及或看不出的维度给 3 分（一般），不要凭空猜测。\n"
            "4. 最后单独一行输出机器可读结果（confidence 为把握，0 到 1）。\n"
            "\n"
            "【输出格式】\n"
            "（一两句话总评学生本次作答的强弱项）\n"
            '【JSON】{"scores": [{"dimension": "维度名", "score": 整数1-5}, '
            '...每个维度一项...], "confidence": 0.0-1.0, "comment": "一句话总评"}'
        )

    @staticmethod
    def _extract_json_objects(text):
        """从混排文本里抓顶层 JSON 对象（花括号配对扫描，字符串里的括号不算）。
        生成器；比正则稳——scores 数组里嵌套 {...} 也不会截断。"""
        s = text or ""
        i, n = 0, len(s)
        while i < n:
            if s[i] != "{":
                i += 1
                continue
            depth, j, in_str, esc = 0, i, False, False
            while j < n:
                c = s[j]
                if in_str:
                    if esc:
                        esc = False
                    elif c == "\\":
                        esc = True
                    elif c == '"':
                        in_str = False
                elif c == '"':
                    in_str = True
                elif c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                    if depth == 0:
                        yield s[i:j + 1]
                        j += 1
                        break
                j += 1
            i = j if j > i else i + 1

    @staticmethod
    def _match_dimension(name, dimensions):
        """模型回的维度名对回清单：精确 → 互相包含 → 无匹配返回 None。"""
        nm = str(name or "").strip()
        if nm in dimensions:
            return nm
        for d in dimensions:
            if nm and (nm in d or d in nm):
                return d
        return None

    @classmethod
    def _parse_dimensions_response(cls, text, dimensions):
        """解析维度打分输出为 {scores, confidence, comment, error}。
        容错：```json``` 代码块 / 花括号配对抓 JSON；分数夹到 [1,5]；
        维度名对不上的条目丢弃。"""
        import re, json
        candidates = []
        m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", (text or "").strip())
        if m:
            candidates.append(m.group(1))
        candidates.extend(cls._extract_json_objects(text or ""))
        obj = None
        for cand in candidates:
            try:
                o = json.loads(cand)
            except Exception:
                continue
            if isinstance(o, dict) and isinstance(o.get("scores"), list):
                obj = o
                break
        if obj is None:
            return {"scores": [], "confidence": 0.0, "comment": "",
                    "error": f"未解析到维度 JSON：{(text or '')[:120]}"}
        scores, seen = [], set()
        for it in obj.get("scores") or []:
            if not isinstance(it, dict):
                continue
            dim = cls._match_dimension(it.get("dimension"), dimensions)
            if dim is None or dim in seen:
                continue
            try:
                sc = int(round(float(it.get("score", 3))))
            except (TypeError, ValueError):
                continue
            scores.append({"dimension": dim,
                           "score": max(1, min(5, sc))})
            seen.add(dim)
        try:
            conf = max(0.0, min(1.0, float(obj.get("confidence", 0))))
        except (TypeError, ValueError):
            conf = 0.0
        comment = str(obj.get("comment", "") or "")[:200]
        return {"scores": scores, "confidence": round(conf, 2),
                "comment": comment, "error": None}

    # ---------------- 题目文档截图转写（v1.25.9，移植自物理自动阅卷/甜瓜阅卷） ----------------

    DOC_PARSE_SYSTEM_PROMPT = (
        "你是严谨的教辅文档录入员。你的任务是把图片中的题目文档（印刷体或清晰的电子排版文字）"
        "逐字转写为结构化纯文本，供阅卷软件自动填充使用。要求：忠实原文，不遗漏、不改写、不补全、"
        "不添加图片里没有的内容；看不清的字符用 [?] 占位。"
        "数学公式简单形式用 Unicode 数学符号书写（上标 ²、下标 ₁、乘 × 或 ·、除 ÷、根号 √、"
        "约等 ≈、度 °）；Unicode 难以表达的复杂结构（分数线、分段函数、矩阵、多重上下限）"
        "可用 LaTeX 记法补充（如 \\frac{v_2-v_1}{a}）；^、_、** 只允许出现在 LaTeX 片段内部。"
    )

    @staticmethod
    def doc_parse_sections(text):
        """把转写文本按【题目】【参考答案】【评分细则】分区，
        返回 {区名: 正文}（缺失/空的区不出现）。"""
        import re
        text = text or ""
        marks = []
        for name in ("题目", "参考答案", "评分细则"):
            m = re.search(r"【%s】" % name, text)
            if m:
                marks.append((m.start(), name))
        marks.sort()
        sections = {}
        for i, (pos, name) in enumerate(marks):
            start = pos + len(name) + 2          # 跳过「【区名】」
            end = marks[i + 1][0] if i + 1 < len(marks) else len(text)
            body = text[start:end].strip()
            if body:
                sections[name] = body
        return sections

    def parse_document(self, image_path, max_tokens=2500):
        """题目文档截图 → 结构化文本（【题目】【参考答案】【评分细则】）。
        配合 doc_parse_sections 分区后自动填充题干/参考答案/评分标准框。"""
        prompt = ("请把图片内容转写为纯文本，并按以下结构分区输出"
                  "（图片里没有的部分省略该标题，不要编造）：\n"
                  "【题目】\n【参考答案】\n【评分细则】")
        return self.chat_with_image(
            prompt, image_path, system=self.DOC_PARSE_SYSTEM_PROMPT,
            max_tokens=max_tokens)

    # 评分细则自动生成（识别完没细则时用）：题目+参考答案(+老师口述分值) → 细则
    RUBRIC_GEN_RULES = (
        "你的输出必须且只能包含以下两个分区（按顺序，用【】标题）：\n"
        "【精简参考答案】把提供的参考答案压缩为「关键步骤+结果」：保留全部与给分相关的"
        "公式、中间量和最终结论，删除铺垫性、解释性文字；若提供的答案本来就简短则原样保留。\n"
        "【评分细则】硬性要求：每个得分点单独一行，行尾标注分值；多个可接受的答案用 | 分隔；"
        "各得分点分值之和必须等于题目满分；涉及公式的步骤可写明「公式列错即使结果对也不给分」。\n"
        "公式记法要求（两个分区都适用）：简单公式用 Unicode 数学符号书写；复杂结构可用 "
        "LaTeX 记法补充；^、_、** 只允许出现在 LaTeX 片段内部。"
    )

    def generate_rubric(self, problem, reference_answer, max_score, hint="",
                        max_tokens=2500):
        """按 题目+参考答案(+分值描述 hint) 生成 【精简参考答案】+【评分细则】。"""
        lines = []
        if problem.strip():
            lines.append("【题目】\n" + problem.strip())
        lines.append("【参考答案】\n" + (reference_answer.strip() or "（未提供，请按物理原理给出标准解答）"))
        lines.append(f"【满分】{max_score} 分")
        if hint.strip():
            lines.append("【老师对分值/给分点的描述】\n" + hint.strip())
        lines.append("请按规定生成分区内容。")
        return self.chat(
            [{"role": "system", "content": self.RUBRIC_GEN_RULES},
             {"role": "user", "content": "\n\n".join(lines)}],
            max_tokens=max_tokens)

    @staticmethod
    def rubric_gen_sections(text):
        """解析 generate_rubric 输出 → {『精简参考答案』/『评分细则』: 正文}。"""
        import re
        text = text or ""
        marks = []
        for name in ("精简参考答案", "评分细则"):
            m = re.search(r"【%s】" % name, text)
            if m:
                marks.append((m.start(), name))
        marks.sort()
        sections = {}
        for i, (pos, name) in enumerate(marks):
            start = pos + len(name) + 2
            end = marks[i + 1][0] if i + 1 < len(marks) else len(text)
            body = text[start:end].strip()
            if body:
                sections[name] = body
        return sections

    def grade_dimensions(self, image, question, subject, rubric="",
                         dimensions=None):
        """学情画像 AI 打维度分（v1.23.0，任务单第五节）：改题时顺手按
        「通用 + 该科专属」维度清单打 1-5 分。返回：
            {"scores": [{"dimension": "计算能力", "score": 3}, ...],
             "confidence": 0.8, "comment": "...", "error": None}
        dimensions 传 None 时按 subject 自动带出（portrait_db 三层框架）；
        image 支持图片路径或 numpy BGR 数组（同 grade_subjective）。
        现有 grade_subjective 及其返回格式不变，本方法独立链路。"""
        if dimensions is None:
            from .portrait_db import dimensions_for_subject
            dimensions = dimensions_for_subject(subject)
        dimensions = list(dimensions) or [
            "审题能力", "理解能力（概括/迁移）",
            "记忆能力（公式/概念能否准确复述）"]
        prompt = self._build_dimensions_prompt(question, subject, rubric,
                                               dimensions)
        sys_msg = self.DIM_SYSTEM_PROMPT
        try:
            if isinstance(image, str):
                text = self.chat_with_image(prompt, image, system=sys_msg)
            else:
                import cv2
                ok, buf = cv2.imencode(".png", image)
                if not ok:
                    return {"scores": [], "confidence": 0.0, "comment": "",
                            "error": "截图编码失败"}
                b64 = base64.b64encode(buf.tobytes()).decode()
                content = [
                    {"type": "text", "text": prompt},
                    {"type": "image_url",
                     "image_url": {"url": f"data:image/png;base64,{b64}"}},
                ]
                text = self.chat([
                    {"role": "system", "content": sys_msg},
                    {"role": "user", "content": content},
                ])
        except LocalLLMError as e:
            return {"scores": [], "confidence": 0.0, "comment": "",
                    "error": str(e)}
        return self._parse_dimensions_response(text, dimensions)
