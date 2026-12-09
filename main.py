import sys
import json
import re
import time
import os
import subprocess
import shutil
import socket
from pathlib import Path
from datetime import datetime

import requests
from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QFrame,
    QSlider,
    QFileDialog,
    QColorDialog,
    QStackedWidget,
    QScrollArea,
    QSizePolicy,
)
from PySide6.QtCore import (
    QThread,
    Signal,
    Qt,
    QRectF,
    QPointF,
    QSize,
    QVariantAnimation,
    QEasingCurve,
    QTimer,
)
from PySide6.QtGui import (
    QPainter,
    QPainterPath,
    QLinearGradient,
    QRadialGradient,
    QColor,
    QPen,
    QBrush,
    QFont,
    QPixmap,
    QImage,
    QAction,
)
from playwright.sync_api import sync_playwright


# ============================================================
# 基础路径与核心配置（完全保留原有路径结构）
# ============================================================

DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"

BASE_DIR = os.path.dirname(os.path.abspath(sys.argv[0]))
BANK_FILE = os.path.join(BASE_DIR, "question_bank.json")
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")

# 稳定的背景图片资源存储目录
def get_assets_dir():
    primary = os.path.join(BASE_DIR, "resources", "backgrounds")
    try:
        os.makedirs(primary, exist_ok=True)
        return primary
    except OSError:
        fallback = os.path.join(
            os.environ.get("LOCALAPPDATA", BASE_DIR),
            "DeepSeekZuxiaAuto",
            "resources",
            "backgrounds",
        )
        os.makedirs(fallback, exist_ok=True)
        return fallback


ASSETS_DIR = get_assets_dir()

# Edge CDP 启动配置
EDGE_PROFILE_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA", BASE_DIR),
    "DeepSeekZuxiaAuto",
    "EdgeProfile",
)


# ============================================================
# Edge CDP 探测与启动（保留原有核心逻辑）
# ============================================================

def find_edge_executable():
    """查找 Microsoft Edge 程序路径。"""
    candidates = [
        os.path.join(
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            "Microsoft", "Edge", "Application", "msedge.exe",
        ),
        os.path.join(
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            "Microsoft", "Edge", "Application", "msedge.exe",
        ),
        os.path.join(
            os.environ.get("LOCALAPPDATA", ""),
            "Microsoft", "Edge", "Application", "msedge.exe",
        ),
        shutil.which("msedge.exe"),
        shutil.which("msedge"),
    ]

    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def cdp_port_is_open(host="127.0.0.1", port=9222):
    """检查本机 CDP 端口是否已经监听。"""
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def launch_edge_cdp(port=9222):
    """使用独立用户目录启动 Edge，并开放本机 CDP 调试端口。"""
    edge = find_edge_executable()
    if not edge:
        raise RuntimeError(
            "没有找到 Microsoft Edge。请确认已安装 Edge，"
            "或将 msedge.exe 加入 PATH。"
        )

    port = int(port)
    if not (1 <= port <= 65535):
        raise ValueError("CDP 端口必须在 1-65535 之间。")

    if cdp_port_is_open(port=port):
        return False, f"127.0.0.1:{port} 已经在监听，直接使用现有浏览器。"

    os.makedirs(EDGE_PROFILE_DIR, exist_ok=True)
    args = [
        edge,
        f"--remote-debugging-port={port}",
        "--remote-debugging-address=127.0.0.1",
        f"--user-data-dir={EDGE_PROFILE_DIR}",
        "--no-first-run",
        "--no-default-browser-check",
        "about:blank",
    ]
    subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )

    deadline = time.time() + 10
    while time.time() < deadline:
        if cdp_port_is_open(port=port):
            return True, f"Edge 已启动，CDP 地址：http://127.0.0.1:{port}"
        time.sleep(0.25)

    raise RuntimeError(
        f"Edge 已尝试启动，但 {port} 端口未能在 10 秒内监听。"
        "请检查是否有其他程序占用该端口。"
    )


# ============================================================
# 文本标准化与本地题库（保留原有核心逻辑）
# ============================================================

def normalize_text(text):
    if not text:
        return ""
    text = str(text)
    text = re.sub(r"\s+", "", text)
    text = re.sub(
        r"[，。！？、；：,.!?;:\"'“”‘’（）()【】\[\]{}<>《》]",
        "",
        text,
    )
    return text.lower()


class QuestionBank:

    def __init__(self, filename):
        self.filename = filename
        self.data = []
        self.load()

    def load(self):
        if not os.path.exists(self.filename):
            self.data = []
            return
        try:
            with open(self.filename, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.data = data if isinstance(data, list) else []
        except Exception:
            self.data = []

    def save(self):
        temp_file = self.filename + ".tmp"
        try:
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
            os.replace(temp_file, self.filename)
        except Exception as e:
            print("题库保存失败：", e)

    def find(self, question):
        target = normalize_text(question)
        if not target:
            return None

        # 精确匹配
        for item in self.data:
            old_question = normalize_text(item.get("question", ""))
            if old_question == target:
                return item

        # 简单模糊匹配
        for item in self.data:
            old_question = normalize_text(item.get("question", ""))
            if not old_question:
                continue
            if len(target) >= 12 and len(old_question) >= 12:
                if target in old_question or old_question in target:
                    return item

        return None

    def add(self, question, answers, source="DeepSeek"):
        now = datetime.now().isoformat(timespec="seconds")
        existing = self.find(question)

        if existing:
            existing["answers"] = answers
            existing["last_seen"] = now
            existing["count"] = existing.get("count", 1) + 1
        else:
            self.data.append(
                {
                    "question": question,
                    "answers": answers,
                    "source": source,
                    "count": 1,
                    "created": now,
                    "last_seen": now,
                }
            )
        self.save()


# ============================================================
# 自动测评工作线程（完全保留原有业务逻辑与信号机制）
# ============================================================

class Worker(QThread):

    log = Signal(str)

    def __init__(self, api_key, model, port, delay):
        super().__init__()
        self.api_key = api_key.strip()
        self.model = model.strip() or "deepseek-flash"
        self.port = port.strip() or "9222"
        try:
            self.delay = float(delay)
        except Exception:
            self.delay = 2.0

        self.stop_flag = False
        self.bank = QuestionBank(BANK_FILE)

    def stop(self):
        self.stop_flag = True
        self.log.emit("正在停止……")

    # ========================================================
    # DeepSeek API 请求
    # ========================================================

    def ask_deepseek(self, question, options):
        if not self.api_key:
            raise RuntimeError("没有填写 DeepSeek API Key")

        option_text = "\n".join(
            [f"{letter}. {text}" for letter, text in options.items()]
        )

        prompt = f"""
请回答下面这道选择题。

题目：
{question}

选项：
{option_text}

要求：

1. 只返回 JSON。
2. 格式必须是：
{{"answers":["A"]}}

3. 多选题例如：
{{"answers":["A","C"]}}

4. 只能返回 A、B、C、D。
5. 不要输出解释。
6. 单选题只返回一个答案。
7. 多选题返回所有正确答案。
"""

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": "你是严谨的计算机课程选择题解答助手。",
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }

        response = requests.post(
            DEEPSEEK_URL,
            headers=headers,
            json=payload,
            timeout=60,
        )

        if response.status_code != 200:
            raise RuntimeError(
                f"DeepSeek HTTP {response.status_code}: {response.text[:500]}"
            )

        data = response.json()
        content = (
            data.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
        )

        if not content:
            raise RuntimeError("DeepSeek 没有返回答案")

        try:
            result = json.loads(content)
        except Exception:
            match = re.search(r"\{.*\}", content, re.S)
            if not match:
                raise RuntimeError("无法解析 DeepSeek 返回：" + content)
            result = json.loads(match.group(0))

        answers = result.get("answers", [])
        if isinstance(answers, str):
            answers = [answers]

        answers = [
            str(x).upper().strip()
            for x in answers
            if str(x).upper().strip() in ["A", "B", "C", "D"]
        ]
        answers = list(dict.fromkeys(answers))

        if not answers:
            raise RuntimeError("DeepSeek 返回了无效答案：" + content)

        return answers

    # ========================================================
    # 检测测评是否完成
    # ========================================================

    def is_completed(self, page):
        try:
            body_text = page.locator("body").inner_text(timeout=3000)
        except Exception:
            return False

        if not body_text:
            return False

        completion_keywords = [
            "恭喜你,本次考评成功",
            "恭喜你，本次考评成功",
            "本次考评成功",
            "考评成功",
            "测评成功",
            "考试完成",
            "测评完成",
            "考评完成",
        ]

        for keyword in completion_keywords:
            if keyword in body_text:
                return True

        return False

    # ========================================================
    # 识别失败页并从右侧目录选择尚未尝试的课时
    # ========================================================

    def is_failure_page(self, page):
        try:
            text = page.locator("body").inner_text(timeout=2000)
            return any(
                word in text
                for word in [
                    "考评失败",
                    "测评失败",
                    "很遗憾！错了",
                    "很遗憾!错了",
                    "很遗憾",
                    "回答错误",
                    "答错了",
                ]
            )
        except Exception:
            return False

    def click_next_uncompleted_course(self, page):
        """从课程目录选择下一个真正未尝试的课时。"""
        def get_item_name(el):
            try:
                default_span = el.locator("span.default")
                if default_span.count() > 0:
                    txt = default_span.first.inner_text(timeout=1000).strip()
                    if txt:
                        return txt
            except Exception:
                pass
            try:
                return el.inner_text(timeout=1000).strip()
            except Exception:
                return ""

        try:
            items = page.locator(".course-menu li.el-menu-item")
            total = items.count()
            pending = []
            failed = []
            passed = 0
            active_name = ""

            for i in range(total):
                item = items.nth(i)
                cls = (item.get_attribute("class") or "").split()
                name = get_item_name(item)

                if "success" in cls:
                    passed += 1
                elif "faild" in cls:
                    failed.append(name)
                elif "is-active" in cls or "menu-active" in cls:
                    active_name = name
                else:
                    pending.append((i, name))

            self.log.emit(
                f"目录扫描：共 {total} 个课时，已通过 {passed} 个，"
                f"未尝试 {len(pending)} 个，失败记录 {len(failed)} 个。"
            )
            if active_name:
                self.log.emit(f"当前课时（本轮跳过）：{active_name}")

            if not pending:
                if failed:
                    self.log.emit(
                        "⚠ 当前没有其他未尝试课时，失败课时不会被算作完成："
                        + "、".join(failed[:8])
                    )
                else:
                    self.log.emit("🎉 右侧目录所有课时均已通过，任务完成。")
                return False

            index, name = pending[0]
            item = items.nth(index)

            # 找到所属章节；章节折叠时先展开。
            chapter = item.locator(
                "xpath=ancestor::li[contains(@class,'el-submenu')][1]"
            )
            submenu = chapter.locator(":scope > ul.el-menu")
            try:
                if not submenu.is_visible():
                    chapter.locator(":scope > .el-submenu__title").click(timeout=3000)
                    page.wait_for_timeout(300)
            except Exception as exc:
                self.log.emit(f"⚠ 展开课时所属章节时出现提示：{exc}")

            item = page.locator(".course-menu li.el-menu-item").nth(index)
            item.scroll_into_view_if_needed(timeout=3000)
            item.click(timeout=5000)
            self.log.emit(f"→ 已点击下一个未尝试课时：{name}，等待页面切换……")

            switched = False
            for _ in range(12):
                if self.stop_flag:
                    return False
                page.wait_for_timeout(500)
                try:
                    target_item = page.locator(".course-menu li.el-menu-item").nth(index)
                    target_cls = (target_item.get_attribute("class") or "").split()
                    is_target_active = (
                        "is-active" in target_cls or "menu-active" in target_cls
                    )

                    active = page.locator(
                        ".course-menu li.el-menu-item.is-active, "
                        ".course-menu li.el-menu-item.menu-active"
                    )
                    active_text = (
                        get_item_name(active.first) if active.count() else ""
                    )
                    body = page.locator("body").inner_text(timeout=800)
                    if (is_target_active or active_text == name) and not any(
                        k in body
                        for k in [
                            "考评失败",
                            "测评失败",
                            "很遗憾！错了",
                            "很遗憾!错了",
                            "很遗憾",
                            "回答错误",
                            "答错了",
                        ]
                    ):
                        switched = True
                        break
                    if is_target_active or (
                        active_text == name and active_text != active_name
                    ):
                        switched = True
                        break
                except Exception:
                    continue

            if not switched:
                self.log.emit(
                    f"⚠ 已点击“{name}”，但暂未确认页面切换；停止本轮，避免重复点击。"
                )
                return False

            self.log.emit(f"✓ 已切换到课时：{name}")
            page.wait_for_timeout(500)
            return True

        except Exception as exc:
            self.log.emit(f"✗ 扫描/选择右侧课时目录失败：{exc}")
            return False

    def wait_success_auto_redirect(self, page):
        self.log.emit("✓ 检测到考评成功，等待系统自动倒计时跳转（最多等待 8 秒）……")
        for _ in range(16):
            if self.stop_flag:
                return False
            time.sleep(0.5)
            try:
                body = page.locator("body").inner_text(timeout=1000)
            except Exception:
                body = ""
            if not any(k in body for k in ["本次考评成功", "考评成功", "测评成功"]):
                self.log.emit("→ 系统已自动跳转，继续处理下一课时。")
                self.click_start_test(page)
                return True
        self.log.emit("⚠ 等待后成功页仍未自动跳转，程序停止，避免重复操作。")
        return False

    # ========================================================
    # 导出失败页面结构
    # ========================================================

    def dump_failure_page(self, page):
        try:
            body_text = page.locator("body").inner_text(timeout=3000)
        except Exception:
            body_text = ""

        if not any(word in body_text for word in ["考评失败", "测评失败", "很遗憾"]):
            return False

        try:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_dir = Path(BASE_DIR) / "debug_pages"
            output_dir.mkdir(parents=True, exist_ok=True)

            html_path = output_dir / f"failure_{stamp}.html"
            text_path = output_dir / f"failure_{stamp}.txt"

            html_path.write_text(page.content(), encoding="utf-8")
            text_path.write_text(body_text, encoding="utf-8")

            self.log.emit("⚠ 检测到考评失败页面，已导出页面结构：")
            self.log.emit(str(html_path))
            self.log.emit(str(text_path))
            return True
        except Exception as exc:
            self.log.emit(f"⚠ 导出失败页面结构时出错：{exc}")
            return False

    # ========================================================
    # 点击开始测评
    # ========================================================

    def click_start_test(self, page):
        try:
            self.log.emit("正在查找“开始测评”按钮……")
            start_clicked = False

            # 方法1：直接找精确文字
            try:
                elements = page.get_by_text("开始测评", exact=True)
                count = elements.count()
                for i in range(count):
                    try:
                        element = elements.nth(i)
                        if element.is_visible():
                            element.click()
                            start_clicked = True
                            self.log.emit("✓ 已点击“开始测评”")
                            break
                    except Exception:
                        continue
            except Exception:
                pass

            # 方法2：按钮
            if not start_clicked:
                try:
                    elements = page.locator(
                        "button, a, input[type='button'], input[type='submit']"
                    )
                    count = elements.count()
                    for i in range(count):
                        try:
                            element = elements.nth(i)
                            if not element.is_visible():
                                continue
                            text = ""
                            try:
                                text = element.inner_text(timeout=1000).strip()
                            except Exception:
                                pass
                            value = element.get_attribute("value") or ""
                            if "开始测评" in text or "开始测评" in value:
                                element.click()
                                start_clicked = True
                                self.log.emit("✓ 已点击“开始测评”")
                                break
                        except Exception:
                            continue
                except Exception:
                    pass

            if not start_clicked:
                self.log.emit("⚠ 没找到“开始测评”，可能已经在答题页面。")
                return

            time.sleep(1)
            self.log.emit("正在检查“是否立即开始？”确认弹窗……")
            confirm_clicked = False

            # 方法1：寻找“确定”
            try:
                elements = page.get_by_text("确定", exact=True)
                count = elements.count()
                for i in range(count):
                    try:
                        element = elements.nth(i)
                        if element.is_visible():
                            element.click()
                            confirm_clicked = True
                            self.log.emit("✓ 已点击“确定”，正式开始测评")
                            break
                    except Exception:
                        continue
            except Exception:
                pass

            # 方法2：按钮查找
            if not confirm_clicked:
                try:
                    elements = page.locator(
                        "button, a, input[type='button'], input[type='submit']"
                    )
                    count = elements.count()
                    for i in range(count):
                        try:
                            element = elements.nth(i)
                            if not element.is_visible():
                                continue
                            text = ""
                            try:
                                text = element.inner_text(timeout=1000).strip()
                            except Exception:
                                pass
                            value = element.get_attribute("value") or ""
                            if text == "确定" or value == "确定":
                                element.click()
                                confirm_clicked = True
                                self.log.emit("✓ 已点击确认按钮")
                                break
                        except Exception:
                            continue
                except Exception:
                    pass

            if not confirm_clicked:
                self.log.emit("⚠ 没检测到“确定”按钮，可能没有确认弹窗。")

            time.sleep(2)

        except Exception as e:
            self.log.emit("开始测评处理失败：" + str(e))

    # ========================================================
    # 提取当前题目
    # ========================================================

    def extract_question(self, page):
        if self.is_completed(page):
            return None, {}

        try:
            body_text = page.locator("body").inner_text(timeout=5000)
        except Exception:
            return None, {}

        if not body_text:
            return None, {}

        if (
            "恭喜你,本次考评成功" in body_text
            or "恭喜你，本次考评成功" in body_text
            or "本次考评成功" in body_text
        ):
            return None, {}

        # 识别选项
        options = {}
        try:
            elements = page.locator(
                "label, li, [class*='option'], [class*='answer'], [class*='choice']"
            )
            count = elements.count()
            for i in range(count):
                try:
                    element = elements.nth(i)
                    if not element.is_visible():
                        continue
                    text = element.inner_text(timeout=1000).strip()
                    if not text:
                        continue
                    text = re.sub(r"\s+", " ", text)
                    match = re.match(
                        r"^\s*([A-D])[\.\、:：\)]\s*(.+)$",
                        text,
                        re.S,
                    )
                    if match:
                        letter = match.group(1).upper()
                        content = match.group(2).strip()
                        if letter not in options:
                            options[letter] = content
                except Exception:
                    continue
        except Exception:
            pass

        # 页面文字兜底识别选项
        if len(options) < 2:
            pattern = re.compile(
                r"(?:^|\n)\s*([A-D])[\.\、:：\)]\s*(.+?)(?=\n\s*[A-D][\.\、:：\)]|\Z)",
                re.S,
            )
            matches = pattern.findall(body_text)
            for letter, content in matches:
                letter = letter.upper()
                content = re.sub(r"\s+", " ", content).strip()
                if letter not in options:
                    options[letter] = content

        # 识别题目
        question = ""
        selectors = [
            ".question-title",
            ".question",
            ".exam-question",
            ".subject-title",
            ".topic-title",
            "[class*='question-title']",
            "[class*='subject-title']",
            "[class*='question']",
            "[class*='topic']",
        ]

        for selector in selectors:
            try:
                elements = page.locator(selector)
                count = elements.count()
                for i in range(count):
                    try:
                        element = elements.nth(i)
                        if not element.is_visible():
                            continue
                        text = element.inner_text(timeout=1000).strip()
                        if len(text) < 5:
                            continue
                        text = re.sub(r"\s+", " ", text)
                        if (
                            "恭喜你" in text
                            or "考评成功" in text
                            or "测评成功" in text
                            or "考评失败" in text
                            or "测评失败" in text
                            or "很遗憾" in text
                        ):
                            continue
                        question = text
                        break
                    except Exception:
                        continue
                if question:
                    break
            except Exception:
                continue

        # 从页面文本兜底找题目
        if not question:
            lines = [
                line.strip()
                for line in body_text.splitlines()
                if line.strip()
            ]
            for line in lines:
                if len(line) < 5:
                    continue
                if re.match(r"^[A-D][\.\、:：\)]", line, re.I):
                    continue
                if line in [
                    "开始测评",
                    "下一题",
                    "下一步",
                    "上一题",
                    "提交",
                    "确定",
                    "取消",
                ]:
                    continue
                if (
                    "恭喜你" in line
                    or "考评成功" in line
                    or "测评成功" in line
                    or "考评失败" in line
                    or "测评失败" in line
                    or "很遗憾" in line
                ):
                    continue
                question = line
                break

        if not question:
            return None, options

        return question, options

    # ========================================================
    # 点击答案
    # ========================================================

    def click_answers(self, page, answers, options):
        clicked = []

        for answer in answers:
            answer = answer.upper().strip()
            if answer not in ["A", "B", "C", "D"]:
                continue

            found = False

            # 根据选项完整文字点击
            option_text = options.get(answer, "")
            if option_text:
                try:
                    elements = page.get_by_text(option_text, exact=False)
                    count = elements.count()
                    for i in range(count):
                        try:
                            element = elements.nth(i)
                            if element.is_visible():
                                element.click()
                                found = True
                                break
                        except Exception:
                            continue
                except Exception:
                    pass

            # 根据 A. / A、 / A: / A)
            if not found:
                patterns = [
                    f"{answer}.",
                    f"{answer}、",
                    f"{answer}:",
                    f"{answer}：",
                    f"{answer})",
                ]
                for pattern in patterns:
                    try:
                        elements = page.get_by_text(pattern, exact=False)
                        count = elements.count()
                        for i in range(count):
                            try:
                                element = elements.nth(i)
                                if element.is_visible():
                                    element.click()
                                    found = True
                                    break
                            except Exception:
                                continue
                        if found:
                            break
                    except Exception:
                        continue

            # XPath 兜底
            if not found:
                try:
                    xpath = (
                        "//*["
                        f"starts-with(normalize-space(text()),'{answer}.') or "
                        f"starts-with(normalize-space(text()),'{answer}、') or "
                        f"starts-with(normalize-space(text()),'{answer}:') or "
                        f"starts-with(normalize-space(text()),'{answer}：') or "
                        f"starts-with(normalize-space(text()),'{answer})')"
                        "]"
                    )
                    elements = page.locator(f"xpath={xpath}")
                    count = elements.count()
                    for i in range(count):
                        try:
                            element = elements.nth(i)
                            if element.is_visible():
                                element.click()
                                found = True
                                break
                        except Exception:
                            continue
                except Exception:
                    pass

            if found:
                clicked.append(answer)

        return clicked

    # ========================================================
    # 点击下一题
    # ========================================================

    def click_next(self, page):
        candidates = ["下一题", "下一步", "下一题目"]

        for text in candidates:
            try:
                elements = page.get_by_text(text, exact=True)
                count = elements.count()
                for i in range(count):
                    try:
                        element = elements.nth(i)
                        if element.is_visible():
                            element.click()
                            return True
                    except Exception:
                        continue
            except Exception:
                continue

        # 按钮兜底
        try:
            elements = page.locator(
                "button, a, input[type='button'], input[type='submit']"
            )
            count = elements.count()
            for i in range(count):
                try:
                    element = elements.nth(i)
                    if not element.is_visible():
                        continue
                    text = ""
                    try:
                        text = element.inner_text(timeout=1000).strip()
                    except Exception:
                        pass
                    value = element.get_attribute("value") or ""
                    if (
                        "下一题" in text
                        or "下一步" in text
                        or "下一题" in value
                        or "下一步" in value
                    ):
                        element.click()
                        return True
                except Exception:
                    continue
        except Exception:
            pass

        return False

    # ========================================================
    # 主程序循环
    # ========================================================

    def run(self):
        self.log.emit("================================")
        self.log.emit("DeepSeek 足下自动测评助手启动")
        self.log.emit("================================")
        self.log.emit(f"题库位置：{BANK_FILE}")

        with sync_playwright() as p:
            try:
                self.log.emit(f"正在连接 Edge CDP 127.0.0.1:{self.port}……")
                browser = p.chromium.connect_over_cdp(
                    f"http://127.0.0.1:{self.port}"
                )
                self.log.emit("✓ Edge CDP 连接成功")

                page = None
                for context in browser.contexts:
                    if not context.pages:
                        continue
                    for candidate in context.pages:
                        try:
                            title = candidate.title()
                            if title:
                                page = candidate
                                break
                        except Exception:
                            continue
                    if page is None:
                        page = context.pages[0]
                    break

                if page is None:
                    raise RuntimeError("没有找到 Edge 中打开的页面。")

                self.log.emit(f"当前页面：{page.url}")

                if self.is_failure_page(page):
                    self.dump_failure_page(page)
                    if not self.click_next_uncompleted_course(page):
                        raise RuntimeError("当前失败页没有可继续的未完成课时。")
                    time.sleep(1.0)
                    self.click_start_test(page)
                elif not self.is_completed(page):
                    self.click_start_test(page)

                question_number = 0
                empty_retry = 0
                failure_page_dumped = False

                while not self.stop_flag:
                    # 成功页：等待网站自己的 5 秒自动跳转
                    if self.is_completed(page):
                        if self.wait_success_auto_redirect(page):
                            question_number = 0
                            empty_retry = 0
                            failure_page_dumped = False
                            continue
                        break

                    # 失败页：导出诊断并选择下一个未完成课时
                    if self.is_failure_page(page):
                        if not failure_page_dumped:
                            failure_page_dumped = self.dump_failure_page(page)
                        if not self.click_next_uncompleted_course(page):
                            break
                        question_number = 0
                        empty_retry = 0
                        failure_page_dumped = False
                        time.sleep(1.0)
                        self.click_start_test(page)
                        time.sleep(0.8)
                        continue

                    # 提取题目
                    question, options = self.extract_question(page)

                    if self.is_completed(page):
                        if self.wait_success_auto_redirect(page):
                            question_number = 0
                            empty_retry = 0
                            failure_page_dumped = False
                            continue
                        break

                    if not question:
                        try:
                            if page.get_by_text("开始测评", exact=True).first.is_visible():
                                self.click_start_test(page)
                                continue
                        except Exception:
                            pass

                        empty_retry += 1
                        self.log.emit(
                            f"⚠ 暂时没有识别到题目，等待页面加载…… ({empty_retry}/5)"
                        )
                        if empty_retry >= 5:
                            self.log.emit("⚠ 连续 5 次没有识别到题目。")
                            self.log.emit("请检查足下页面是否正常显示。")
                            break
                        time.sleep(1)
                        continue

                    empty_retry = 0
                    question_number += 1

                    self.log.emit("")
                    self.log.emit(f"第 {question_number} 题")
                    self.log.emit(f"题目：{question}")

                    if not options:
                        self.log.emit("⚠ 未识别到选项。")
                        time.sleep(1)
                        continue

                    for letter in ["A", "B", "C", "D"]:
                        if letter in options:
                            self.log.emit(f"{letter}. {options[letter]}")

                    # 查本地题库
                    local = self.bank.find(question)
                    answers = None

                    if local:
                        answers = local.get("answers", [])
                        self.log.emit("✓ 本地题库命中")
                        self.log.emit("本地答案：" + ", ".join(answers))
                    else:
                        self.log.emit("本地题库未命中。")
                        self.log.emit("正在请求 DeepSeek……")
                        try:
                            answers = self.ask_deepseek(question, options)
                            self.log.emit("DeepSeek 答案：" + ", ".join(answers))
                            self.bank.add(question, answers, "DeepSeek")
                            self.log.emit("✓ 已自动记录到本地题库。")
                        except Exception as e:
                            self.log.emit("✗ DeepSeek 请求失败：" + str(e))
                            time.sleep(2)
                            continue

                    # 点击答案
                    clicked = self.click_answers(page, answers, options)
                    if clicked:
                        self.log.emit("✓ 已选择：" + ", ".join(clicked))
                    else:
                        self.log.emit("⚠ 没有成功点击答案。")
                        time.sleep(1)
                        continue

                    time.sleep(self.delay)
                    if self.stop_flag:
                        break

                    # 点击下一题
                    if self.is_completed(page):
                        if self.wait_success_auto_redirect(page):
                            question_number = 0
                            empty_retry = 0
                            failure_page_dumped = False
                            continue
                        break

                    next_clicked = self.click_next(page)
                    if next_clicked:
                        self.log.emit("→ 已点击“下一题”")
                    else:
                        time.sleep(0.5)
                        if self.is_completed(page):
                            self.log.emit("🎉 测评完成！")
                            break
                        self.log.emit("⚠ 没找到“下一题”按钮。")

                    time.sleep(max(0.5, self.delay))

            except Exception as e:
                self.log.emit("")
                self.log.emit(f"错误：{type(e).__name__}: {e}")
            finally:
                self.log.emit("")
                self.log.emit("程序已结束。")


# ============================================================
# Apple Liquid Glass 主题与视觉管理引擎
# ============================================================

THEME_PRESETS = [
    {"name": "海盐蓝", "hex": "#3B82F6", "secondary": "#60A5FA"},
    {"name": "薄荷绿", "hex": "#10B981", "secondary": "#34D399"},
    {"name": "薰衣草紫", "hex": "#8B5CF6", "secondary": "#A78BFA"},
    {"name": "玫瑰粉", "hex": "#F43F5E", "secondary": "#FB7185"},
    {"name": "琥珀橙", "hex": "#F59E0B", "secondary": "#FBBF24"},
    {"name": "冰川青", "hex": "#06B6D4", "secondary": "#22D3EE"},
]

DEFAULT_UI_SETTINGS = {
    "dark_mode": True,
    "theme_preset": "海盐蓝",
    "custom_color": "#3B82F6",
    "use_custom_color": False,
    "background_image": "",
    "overlay_opacity": 28,   # 0 - 85 (%)
    "glass_opacity": 58,     # 20 - 92 (%)
    "blur_radius": 8,        # 0 - 40 (px)
}


class ThemeEngine:
    """集中管理主题色、深浅色模式与色彩衍生计算。"""

    def __init__(self):
        self.settings = dict(DEFAULT_UI_SETTINGS)

    def load_from_dict(self, ui_dict):
        if not isinstance(ui_dict, dict):
            return
        self.settings["dark_mode"] = bool(
            ui_dict.get("dark_mode", DEFAULT_UI_SETTINGS["dark_mode"])
        )
        preset = str(
            ui_dict.get("theme_preset", DEFAULT_UI_SETTINGS["theme_preset"])
        )
        if not any(p["name"] == preset for p in THEME_PRESETS):
            preset = DEFAULT_UI_SETTINGS["theme_preset"]
        self.settings["theme_preset"] = preset

        custom_hex = str(
            ui_dict.get("custom_color", DEFAULT_UI_SETTINGS["custom_color"])
        )
        if not QColor(custom_hex).isValid():
            custom_hex = DEFAULT_UI_SETTINGS["custom_color"]
        self.settings["custom_color"] = custom_hex

        self.settings["use_custom_color"] = bool(
            ui_dict.get("use_custom_color", DEFAULT_UI_SETTINGS["use_custom_color"])
        )

        bg_path = str(ui_dict.get("background_image", "") or "")
        if bg_path and not os.path.isabs(bg_path):
            bg_path = os.path.join(BASE_DIR, bg_path)
        self.settings["background_image"] = bg_path if os.path.isfile(bg_path) else ""

        try:
            overlay = int(ui_dict.get("overlay_opacity", DEFAULT_UI_SETTINGS["overlay_opacity"]))
            self.settings["overlay_opacity"] = max(0, min(85, overlay))
        except Exception:
            self.settings["overlay_opacity"] = DEFAULT_UI_SETTINGS["overlay_opacity"]

        try:
            glass = int(ui_dict.get("glass_opacity", DEFAULT_UI_SETTINGS["glass_opacity"]))
            self.settings["glass_opacity"] = max(20, min(92, glass))
        except Exception:
            self.settings["glass_opacity"] = DEFAULT_UI_SETTINGS["glass_opacity"]

        try:
            blur = int(ui_dict.get("blur_radius", DEFAULT_UI_SETTINGS["blur_radius"]))
            self.settings["blur_radius"] = max(0, min(40, blur))
        except Exception:
            self.settings["blur_radius"] = DEFAULT_UI_SETTINGS["blur_radius"]

    def export_dict(self):
        data = dict(self.settings)
        bg = data.get("background_image", "")
        if bg and os.path.isfile(bg):
            try:
                rel = os.path.relpath(bg, BASE_DIR)
                if not rel.startswith(".."):
                    data["background_image"] = rel
            except Exception:
                pass
        return data

    @property
    def is_dark(self):
        return self.settings["dark_mode"]

    @property
    def primary_color(self):
        if self.settings["use_custom_color"]:
            c = QColor(self.settings["custom_color"])
            if c.isValid():
                return c
        preset_name = self.settings["theme_preset"]
        for item in THEME_PRESETS:
            if item["name"] == preset_name:
                return QColor(item["hex"])
        return QColor("#3B82F6")

    @property
    def accent_label(self):
        if self.settings["use_custom_color"]:
            return f"自定义 ({self.primary_color.name().upper()})"
        return self.settings["theme_preset"]

    def text_primary(self):
        return QColor("#F8FAFC") if self.is_dark else QColor("#0F172A")

    def text_secondary(self):
        return QColor("#CBD5E1") if self.is_dark else QColor("#475569")

    def text_muted(self):
        return QColor("#94A3B8") if self.is_dark else QColor("#64748B")

    def glass_alpha(self):
        return int(255 * (self.settings["glass_opacity"] / 100.0))

    def overlay_alpha(self):
        return int(255 * (self.settings["overlay_opacity"] / 100.0))


# ============================================================
# 高性能缓存背景渲染器（支持缩放、模糊与遮罩缓存）
# ============================================================

class BackgroundCacheRenderer:
    """对背景模糊和窗口尺寸合成进行双层缓存，防止频繁重算导致卡顿。"""

    def __init__(self):
        self._source_path = None
        self._source_image = QImage()
        self._blurred_key = None
        self._blurred_pixmap = QPixmap()
        self._final_key = None
        self._final_pixmap = QPixmap()

    def invalidate(self):
        self._blurred_key = None
        self._blurred_pixmap = QPixmap()
        self._final_key = None
        self._final_pixmap = QPixmap()

    def _load_source(self, path):
        if path == self._source_path and not self._source_image.isNull():
            return self._source_image
        self._source_path = path
        img = QImage(path)
        if not img.isNull():
            img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        self._source_image = img
        self.invalidate()
        return self._source_image

    def _apply_gaussian_blur(self, img: QImage, radius: int) -> QPixmap:
        """使用原生 QPainter 多级双线性金字塔滤波实现高性能平滑模糊，避免离屏场景透明失效。"""
        if img.isNull():
            return QPixmap()
        if radius <= 0:
            return QPixmap.fromImage(img)

        # 限制工作画布最大边为 960px，兼顾高清晰度与缩放流畅度
        max_dim = 960
        if img.width() > max_dim or img.height() > max_dim:
            work = img.scaled(
                max_dim,
                max_dim,
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
        else:
            work = img

        src_pix = QPixmap.fromImage(work)
        w, h = src_pix.width(), src_pix.height()
        if w <= 2 or h <= 2:
            return src_pix

        # 根据模糊半径计算降采样倍率与多轮平滑次数
        factor = 1.0 + (radius / 40.0) * 14.0
        passes = 1 if radius < 10 else (2 if radius < 24 else 3)

        current = src_pix
        for step in range(passes):
            step_factor = max(1.3, factor ** ((step + 1) / passes))
            dw = max(12, int(w / step_factor))
            dh = max(12, int(h / step_factor))
            down = current.scaled(dw, dh, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            current = down.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

        return current

    def render_background(self, painter: QPainter, rect: QRectF, theme: ThemeEngine):
        w = max(1, int(rect.width()))
        h = max(1, int(rect.height()))
        bg_path = theme.settings.get("background_image", "")
        blur_radius = theme.settings.get("blur_radius", 8)
        overlay_alpha = theme.overlay_alpha()
        is_dark = theme.is_dark
        primary_hex = theme.primary_color.name()

        final_key = (w, h, bg_path, blur_radius, overlay_alpha, is_dark, primary_hex)
        if final_key == self._final_key and not self._final_pixmap.isNull():
            painter.drawPixmap(0, 0, self._final_pixmap)
            return

        canvas = QPixmap(w, h)
        canvas.fill(QColor("#090E1A") if is_dark else QColor("#EEF3FA"))
        p = QPainter(canvas)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)

        has_image = False
        if bg_path and os.path.isfile(bg_path):
            img = self._load_source(bg_path)
            if not img.isNull():
                has_image = True
                blur_key = (bg_path, blur_radius)
                if blur_key != self._blurred_key or self._blurred_pixmap.isNull():
                    self._blurred_pixmap = self._apply_gaussian_blur(img, blur_radius)
                    self._blurred_key = blur_key

                # 等比裁切铺满整个窗口 (Aspect-Fill)
                scaled_bg = self._blurred_pixmap.scaled(
                    w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
                )
                sx = max(0, (scaled_bg.width() - w) // 2)
                sy = max(0, (scaled_bg.height() - h) // 2)
                p.drawPixmap(0, 0, scaled_bg, sx, sy, w, h)

                # 绘制可读性保护遮罩层
                if overlay_alpha > 0:
                    scrim_color = (
                        QColor(10, 15, 28, overlay_alpha)
                        if is_dark
                        else QColor(244, 247, 252, overlay_alpha)
                    )
                    p.fillRect(0, 0, w, h, scrim_color)

                # 叠加轻微主题色氛围光晕
                glow = QRadialGradient(QPointF(w * 0.15, h * 0.12), max(w, h) * 0.65)
                c1 = QColor(theme.primary_color)
                c1.setAlpha(32 if is_dark else 22)
                c2 = QColor(theme.primary_color)
                c2.setAlpha(0)
                glow.setColorAt(0.0, c1)
                glow.setColorAt(1.0, c2)
                p.fillRect(0, 0, w, h, glow)

        if not has_image:
            # 默认 Apple Liquid Glass 氛围网格渐变背景
            base_grad = QLinearGradient(0, 0, w, h)
            if is_dark:
                base_grad.setColorAt(0.0, QColor("#090E1A"))
                base_grad.setColorAt(0.5, QColor("#0F172A"))
                base_grad.setColorAt(1.0, QColor("#0B1221"))
            else:
                base_grad.setColorAt(0.0, QColor("#EEF3FA"))
                base_grad.setColorAt(0.5, QColor("#E4ECF7"))
                base_grad.setColorAt(1.0, QColor("#DCE6F4"))
            p.fillRect(0, 0, w, h, base_grad)

            # 左上主主题色柔和光斑
            orb1 = QRadialGradient(QPointF(w * 0.16, h * 0.16), max(w, h) * 0.58)
            c_top = QColor(theme.primary_color)
            c_top.setAlpha(88 if is_dark else 65)
            c_clear = QColor(theme.primary_color)
            c_clear.setAlpha(0)
            orb1.setColorAt(0.0, c_top)
            orb1.setColorAt(1.0, c_clear)
            p.fillRect(0, 0, w, h, orb1)

            # 右下二次弥散光斑
            orb2 = QRadialGradient(QPointF(w * 0.86, h * 0.84), max(w, h) * 0.55)
            c_bot = QColor(theme.primary_color).lighter(125 if is_dark else 110)
            c_bot.setAlpha(68 if is_dark else 52)
            orb2.setColorAt(0.0, c_bot)
            orb2.setColorAt(1.0, c_clear)
            p.fillRect(0, 0, w, h, orb2)

            # 用户遮罩调节对默认背景也产生细腻明暗层次
            if overlay_alpha > 0:
                extra_scrim = QColor(6, 10, 20, int(overlay_alpha * 0.45)) if is_dark else QColor(255, 255, 255, int(overlay_alpha * 0.45))
                p.fillRect(0, 0, w, h, extra_scrim)

        p.end()
        self._final_pixmap = canvas
        self._final_key = final_key
        painter.drawPixmap(0, 0, self._final_pixmap)


# ============================================================
# 原生 QPainter 液体玻璃组件库
# ============================================================

class LiquidGlassCard(QFrame):
    """Apple Liquid Glass 液体玻璃卡片：半透明填充 + 顶部折射高光 + 渐变边缘高光 + 柔和投影。"""

    def __init__(self, theme: ThemeEngine, radius=18, elevation=1.0, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.radius = radius
        self.elevation = elevation
        self.setAttribute(Qt.WA_TranslucentBackground, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        # 预留四周轻微边距用于绘制柔和多层投影
        pad_x = 5.0
        pad_top = 3.0
        pad_bottom = 7.0
        card_rect = QRectF(
            pad_x,
            pad_top,
            max(10.0, self.width() - pad_x * 2),
            max(10.0, self.height() - (pad_top + pad_bottom)),
        )

        is_dark = self.theme.is_dark
        alpha = self.theme.glass_alpha()
        primary = self.theme.primary_color

        # 1. 多层柔和扩散阴影
        shadow_steps = [
            (4.5, 4.0, int(24 * self.elevation) if is_dark else int(14 * self.elevation)),
            (2.5, 2.0, int(34 * self.elevation) if is_dark else int(18 * self.elevation)),
            (1.0, 1.0, int(42 * self.elevation) if is_dark else int(22 * self.elevation)),
        ]
        for spread, y_off, s_alpha in shadow_steps:
            s_rect = card_rect.adjusted(-spread, -spread + y_off, spread, spread + y_off)
            s_path = QPainterPath()
            s_path.addRoundedRect(s_rect, self.radius + spread * 0.5, self.radius + spread * 0.5)
            s_color = QColor(2, 6, 18, min(255, s_alpha)) if is_dark else QColor(15, 23, 42, min(255, s_alpha))
            painter.fillPath(s_path, s_color)

        # 2. 玻璃主体半透明渐变基底
        body_path = QPainterPath()
        body_path.addRoundedRect(card_rect, self.radius, self.radius)

        bg_grad = QLinearGradient(card_rect.topLeft(), card_rect.bottomRight())
        if is_dark:
            c_start = QColor(26, 36, 56, min(245, int(alpha * 1.08)))
            c_end = QColor(15, 23, 42, min(245, int(alpha * 0.94)))
        else:
            c_start = QColor(255, 255, 255, min(248, int(alpha * 1.12)))
            c_end = QColor(244, 248, 255, min(245, int(alpha * 0.96)))
        bg_grad.setColorAt(0.0, c_start)
        bg_grad.setColorAt(1.0, c_end)
        painter.fillPath(body_path, bg_grad)

        # 3. 液体玻璃内部折射光泽与左上微光
        painter.save()
        painter.setClipPath(body_path)

        sheen = QLinearGradient(
            card_rect.left(),
            card_rect.top(),
            card_rect.left() + card_rect.width() * 0.45,
            card_rect.top() + card_rect.height() * 0.55,
        )
        if is_dark:
            sheen.setColorAt(0.0, QColor(255, 255, 255, 26))
            sheen.setColorAt(0.5, QColor(255, 255, 255, 7))
            sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        else:
            sheen.setColorAt(0.0, QColor(255, 255, 255, 110))
            sheen.setColorAt(0.55, QColor(255, 255, 255, 28))
            sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(card_rect, sheen)

        # 主题色极柔内反射
        tint_glow = QRadialGradient(card_rect.topLeft(), max(card_rect.width(), card_rect.height()) * 0.65)
        t_c = QColor(primary)
        t_c.setAlpha(20 if is_dark else 16)
        t_end = QColor(primary)
        t_end.setAlpha(0)
        tint_glow.setColorAt(0.0, t_c)
        tint_glow.setColorAt(1.0, t_end)
        painter.fillRect(card_rect, tint_glow)

        # 4. 内部 1px 顶部高光倒角
        inner_rect = card_rect.adjusted(1.0, 1.0, -1.0, -1.0)
        inner_pen = QPen(QColor(255, 255, 255, 28 if is_dark else 150), 1.0)
        painter.setPen(inner_pen)
        painter.drawRoundedRect(inner_rect, max(4.0, self.radius - 1.0), max(4.0, self.radius - 1.0))
        painter.restore()

        # 5. 外部玻璃边缘高光轮廓
        rim_grad = QLinearGradient(card_rect.topLeft(), card_rect.bottomRight())
        if is_dark:
            rim_grad.setColorAt(0.0, QColor(255, 255, 255, 95))
            rim_grad.setColorAt(0.45, QColor(255, 255, 255, 32))
            rim_c2 = QColor(primary)
            rim_c2.setAlpha(65)
            rim_grad.setColorAt(1.0, rim_c2)
        else:
            rim_grad.setColorAt(0.0, QColor(255, 255, 255, 235))
            rim_grad.setColorAt(0.5, QColor(255, 255, 255, 130))
            rim_c2 = QColor(primary)
            rim_c2.setAlpha(75)
            rim_grad.setColorAt(1.0, rim_c2)

        painter.setPen(QPen(QBrush(rim_grad), 1.2))
        painter.drawRoundedRect(card_rect, self.radius, self.radius)


class LiquidButton(QPushButton):
    """支持悬停/按压流体微动画的玻璃质感按钮。"""

    def __init__(self, text="", theme: ThemeEngine = None, variant="secondary", radius=12, parent=None):
        super().__init__(text, parent)
        self.theme = theme
        self.variant = variant  # "primary" | "secondary" | "danger" | "ghost"
        self.radius = radius
        self._hover_progress = 0.0
        self._press_progress = 0.0

        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_TranslucentBackground, True)

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(170)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_val)

        self._press_anim = QVariantAnimation(self)
        self._press_anim.setDuration(110)
        self._press_anim.setEasingCurve(QEasingCurve.OutQuad)
        self._press_anim.valueChanged.connect(self._on_press_val)

    def _on_hover_val(self, val):
        self._hover_progress = float(val)
        self.update()

    def _on_press_val(self, val):
        self._press_progress = float(val)
        self.update()

    def enterEvent(self, event):
        if self.isEnabled():
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover_progress)
            self._hover_anim.setEndValue(1.0)
            self._hover_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover_progress)
        self._hover_anim.setEndValue(0.0)
        self._hover_anim.start()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if self.isEnabled() and event.button() == Qt.LeftButton:
            self._press_anim.stop()
            self._press_anim.setStartValue(self._press_progress)
            self._press_anim.setEndValue(1.0)
            self._press_anim.start()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._press_anim.stop()
        self._press_anim.setStartValue(self._press_progress)
        self._press_anim.setEndValue(0.0)
        self._press_anim.start()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        inset = 1.5 + self._press_progress * 1.2
        rect = QRectF(inset, inset, max(6.0, self.width() - inset * 2), max(6.0, self.height() - inset * 2))
        path = QPainterPath()
        path.addRoundedRect(rect, self.radius, self.radius)

        is_dark = self.theme.is_dark if self.theme else True
        primary = self.theme.primary_color if self.theme else QColor("#3B82F6")
        enabled = self.isEnabled()

        if not enabled:
            bg = QColor(51, 65, 85, 95) if is_dark else QColor(203, 213, 225, 130)
            painter.fillPath(path, bg)
            painter.setPen(QPen(QColor(255, 255, 255, 25 if is_dark else 90), 1.0))
            painter.drawRoundedRect(rect, self.radius, self.radius)
            text_color = QColor(148, 163, 184, 150) if is_dark else QColor(100, 116, 139, 160)
            painter.setPen(text_color)
            painter.setFont(self.font())
            painter.drawText(rect, Qt.AlignCenter, self.text())
            return

        if self.variant == "primary":
            c1 = QColor(primary).lighter(int(108 + self._hover_progress * 14 - self._press_progress * 12))
            c2 = QColor(primary).darker(int(112 - self._hover_progress * 8 + self._press_progress * 10))
            c1.setAlpha(232)
            c2.setAlpha(242)
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            grad.setColorAt(0.0, c1)
            grad.setColorAt(1.0, c2)
            painter.fillPath(path, grad)

            # 顶部液体高光层
            painter.save()
            painter.setClipPath(path)
            top_glaze = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.center().y())
            top_glaze.setColorAt(0.0, QColor(255, 255, 255, int(72 + self._hover_progress * 28)))
            top_glaze.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.fillRect(rect, top_glaze)
            painter.restore()

            rim = QLinearGradient(rect.topLeft(), rect.bottomRight())
            rim.setColorAt(0.0, QColor(255, 255, 255, 185))
            rim.setColorAt(1.0, QColor(255, 255, 255, 55))
            painter.setPen(QPen(QBrush(rim), 1.2))
            painter.drawRoundedRect(rect, self.radius, self.radius)
            text_color = QColor("#FFFFFF")

        elif self.variant == "danger":
            base_red = QColor("#EF4444")
            c1 = base_red.lighter(int(106 + self._hover_progress * 14))
            c2 = QColor("#DC2626").darker(int(108 + self._press_progress * 10))
            c1.setAlpha(225)
            c2.setAlpha(238)
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            grad.setColorAt(0.0, c1)
            grad.setColorAt(1.0, c2)
            painter.fillPath(path, grad)

            painter.save()
            painter.setClipPath(path)
            top_glaze = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.center().y())
            top_glaze.setColorAt(0.0, QColor(255, 255, 255, 65))
            top_glaze.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.fillRect(rect, top_glaze)
            painter.restore()

            painter.setPen(QPen(QColor(255, 255, 255, 150), 1.1))
            painter.drawRoundedRect(rect, self.radius, self.radius)
            text_color = QColor("#FFFFFF")

        elif self.variant == "ghost":
            if self._hover_progress > 0.01:
                tint = QColor(primary)
                tint.setAlpha(int(36 * self._hover_progress))
                painter.fillPath(path, tint)
                painter.setPen(QPen(QColor(primary.red(), primary.green(), primary.blue(), int(90 * self._hover_progress)), 1.0))
                painter.drawRoundedRect(rect, self.radius, self.radius)
            text_color = QColor(primary) if self._hover_progress > 0.35 else (
                self.theme.text_secondary() if self.theme else QColor("#CBD5E1")
            )

        else:  # "secondary" 玻璃次级按钮（交互状态受主题色影响）
            base_bg = QColor(30, 41, 59, 155) if is_dark else QColor(255, 255, 255, 185)
            painter.fillPath(path, base_bg)

            if self._hover_progress > 0.01:
                hover_tint = QColor(primary)
                hover_tint.setAlpha(int((55 if is_dark else 42) * self._hover_progress))
                painter.fillPath(path, hover_tint)

            rim = QLinearGradient(rect.topLeft(), rect.bottomRight())
            if self._hover_progress > 0.1:
                p_rim = QColor(primary)
                p_rim.setAlpha(int(110 + 115 * self._hover_progress))
                rim.setColorAt(0.0, QColor(255, 255, 255, 190 if not is_dark else 130))
                rim.setColorAt(1.0, p_rim)
            else:
                rim.setColorAt(0.0, QColor(255, 255, 255, 95 if is_dark else 220))
                rim.setColorAt(1.0, QColor(255, 255, 255, 30 if is_dark else 110))

            painter.setPen(QPen(QBrush(rim), 1.15))
            painter.drawRoundedRect(rect, self.radius, self.radius)
            text_color = self.theme.text_primary() if self.theme else QColor("#F8FAFC")

        painter.setPen(text_color)
        painter.setFont(self.font())
        painter.drawText(rect, Qt.AlignCenter, self.text())


class ThemeSwatchButton(QPushButton):
    """设置页面的主题色玻璃圆章按钮。"""

    def __init__(self, name: str, color_hex: str, theme: ThemeEngine, parent=None):
        super().__init__(parent)
        self.preset_name = name
        self.swatch_color = QColor(color_hex)
        self.theme = theme
        self.selected = False
        self._hover = 0.0
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(44)
        self.setMinimumWidth(116)
        self.setAttribute(Qt.WA_TranslucentBackground, True)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.valueChanged.connect(self._on_anim)

    def _on_anim(self, v):
        self._hover = float(v)
        self.update()

    def set_selected(self, flag: bool):
        self.selected = flag
        self.update()

    def enterEvent(self, event):
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(1.0)
        self._anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(0.0)
        self._anim.start()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        rect = QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)

        is_dark = self.theme.is_dark
        bg = QColor(24, 34, 52, 165) if is_dark else QColor(255, 255, 255, 195)
        painter.fillPath(path, bg)

        if self.selected or self._hover > 0.01:
            tint = QColor(self.swatch_color)
            tint.setAlpha(48 if self.selected else int(26 * self._hover))
            painter.fillPath(path, tint)

        if self.selected:
            pen = QPen(self.swatch_color, 1.8)
        else:
            border_c = QColor(255, 255, 255, 70 if is_dark else 190)
            pen = QPen(border_c, 1.1)
        painter.setPen(pen)
        painter.drawRoundedRect(rect, 12, 12)

        # 左侧立体色球
        orb_r = 9.0
        orb_center = QPointF(rect.left() + 20.0, rect.center().y())
        orb_grad = QRadialGradient(orb_center - QPointF(2.5, 2.5), orb_r * 1.4)
        orb_grad.setColorAt(0.0, self.swatch_color.lighter(135))
        orb_grad.setColorAt(0.7, self.swatch_color)
        orb_grad.setColorAt(1.0, self.swatch_color.darker(120))
        painter.setPen(Qt.NoPen)
        painter.setBrush(orb_grad)
        painter.drawEllipse(orb_center, orb_r, orb_r)

        if self.selected:
            painter.setPen(QPen(QColor("#FFFFFF"), 1.6))
            painter.drawLine(
                QPointF(orb_center.x() - 3.5, orb_center.y()),
                QPointF(orb_center.x() - 0.8, orb_center.y() + 3.0),
            )
            painter.drawLine(
                QPointF(orb_center.x() - 0.8, orb_center.y() + 3.0),
                QPointF(orb_center.x() + 4.2, orb_center.y() - 3.0),
            )

        # 右侧色名文字
        text_rect = QRectF(rect.left() + 36.0, rect.top(), rect.width() - 42.0, rect.height())
        painter.setPen(self.theme.text_primary())
        f = self.font()
        f.setPointSize(9)
        f.setBold(self.selected)
        painter.setFont(f)
        painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, self.preset_name)


class StatusPill(QWidget):
    """顶部当前主题状态玻璃胶囊标签。"""

    clicked = Signal()

    def __init__(self, theme: ThemeEngine, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(34)
        self.setAttribute(Qt.WA_TranslucentBackground, True)

    def sizeHint(self):
        return QSize(185, 34)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, rect.height() / 2.0, rect.height() / 2.0)

        is_dark = self.theme.is_dark
        bg = QColor(22, 32, 50, 165) if is_dark else QColor(255, 255, 255, 195)
        painter.fillPath(path, bg)

        rim = QColor(255, 255, 255, 75 if is_dark else 210)
        painter.setPen(QPen(rim, 1.0))
        painter.drawRoundedRect(rect, rect.height() / 2.0, rect.height() / 2.0)

        # 主题色状态指示圆点
        dot_center = QPointF(rect.left() + 16.0, rect.center().y())
        painter.setPen(Qt.NoPen)
        painter.setBrush(self.theme.primary_color)
        painter.drawEllipse(dot_center, 5.0, 5.0)

        mode_str = "深色" if is_dark else "浅色"
        label = f"{mode_str} · {self.theme.accent_label}"
        text_rect = QRectF(rect.left() + 28.0, rect.top(), rect.width() - 36.0, rect.height())
        painter.setPen(self.theme.text_primary())
        f = self.font()
        f.setPointSize(9)
        f.setWeight(QFont.Medium)
        painter.setFont(f)
        painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, label)


# ============================================================
# 平滑页面切换容器（基于双缓冲快照渐变位移，绝不触发子控件阴影冲突）
# ============================================================

class SmoothStackedWidget(QStackedWidget):
    """主界面与设置页之间的流畅微位移淡入淡出切换容器。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._animating = False
        self._progress = 0.0
        self._old_pixmap = QPixmap()
        self._new_pixmap = QPixmap()
        self._direction = 1

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(220)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_step)
        self._anim.finished.connect(self._on_done)

    def slide_to_index(self, index: int):
        if index == self.currentIndex() or index < 0 or index >= self.count():
            return
        if self._animating:
            self._anim.stop()
            self._animating = False

        old_w = self.currentWidget()
        new_w = self.widget(index)
        if not old_w or not new_w:
            self.setCurrentIndex(index)
            if self.parentWidget():
                self.parentWidget().update()
            return

        self._direction = 1 if index > self.currentIndex() else -1
        new_w.resize(self.size())
        self._old_pixmap = old_w.grab()
        self._new_pixmap = new_w.grab()

        old_w.hide()
        self.setCurrentIndex(index)
        new_w.show()

        self._animating = True
        self._progress = 0.0
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()
        if self.parentWidget():
            self.parentWidget().update()

    def _on_step(self, val):
        self._progress = float(val)
        self.update()

    def _on_done(self):
        self._animating = False
        self._old_pixmap = QPixmap()
        self._new_pixmap = QPixmap()
        for i in range(self.count()):
            w = self.widget(i)
            if w:
                w.setVisible(i == self.currentIndex())
        self.update()
        if self.parentWidget():
            self.parentWidget().update()

    def paintEvent(self, event):
        if not self._animating:
            super().paintEvent(event)
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        offset = 24.0 * self._direction
        p = self._progress

        # 旧页面淡出并轻微偏移
        if not self._old_pixmap.isNull():
            painter.setOpacity(max(0.0, 1.0 - p * 1.15))
            painter.drawPixmap(QPointF(-offset * p, 0.0), self._old_pixmap)

        # 新页面淡入并归位
        if not self._new_pixmap.isNull():
            painter.setOpacity(min(1.0, p))
            painter.drawPixmap(QPointF(offset * (1.0 - p), 0.0), self._new_pixmap)


# ============================================================
# 主窗口（主页面 + 独立设置页面）
# ============================================================

class MainWindow(QWidget):

    def __init__(self):
        super().__init__()
        self.worker = None
        self.theme = ThemeEngine()
        self.bg_renderer = BackgroundCacheRenderer()

        # 用于设置页面的即时预览与取消回滚
        self._saved_ui_snapshot = dict(DEFAULT_UI_SETTINGS)
        self._pending_temp_bg_files = []

        self.setObjectName("LiquidMainWindow")
        self.setWindowTitle("DeepSeek 足下自动测评助手")
        self.resize(940, 730)
        self.setMinimumSize(780, 580)

        self._load_all_config()
        self._build_ui()
        self._apply_dynamic_styles()

    # ========================================================
    # 构建整体界面层级（主页面与设置页面完全独立，互不重叠）
    # ========================================================

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 顶层页面堆栈：索引 0 = 主工作台完整页面，索引 1 = 独立外观与设置完整页面
        self.stack = SmoothStackedWidget(self)
        self.main_page = self._create_main_page()
        self.settings_page = self._create_settings_page()
        self.stack.addWidget(self.main_page)
        self.stack.addWidget(self.settings_page)

        root.addWidget(self.stack, 1)

    # ========================================================
    # 构建主界面工作台 (Page 0)
    # ========================================================

    def _create_main_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("transparentPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(14)

        # ----------------------------------------------------
        # 1. 主界面顶部悬浮玻璃导航栏
        # ----------------------------------------------------
        self.header_card = LiquidGlassCard(self.theme, radius=18, elevation=0.9)
        header_layout = QHBoxLayout(self.header_card)
        header_layout.setContentsMargins(20, 14, 20, 14)
        header_layout.setSpacing(14)

        self.logo_badge = QLabel("✦")
        self.logo_badge.setObjectName("logoBadge")
        self.logo_badge.setFixedSize(42, 42)
        self.logo_badge.setAlignment(Qt.AlignCenter)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.app_title = QLabel("DeepSeek 足下自动测评助手")
        self.app_title.setObjectName("appTitle")
        self.app_subtitle = QLabel("本地题库优先匹配 · Edge CDP 接管 · Apple Liquid Glass 界面")
        self.app_subtitle.setObjectName("appSubtitle")
        title_col.addWidget(self.app_title)
        title_col.addWidget(self.app_subtitle)

        header_layout.addWidget(self.logo_badge)
        header_layout.addLayout(title_col)
        header_layout.addStretch()

        self.status_pill = StatusPill(self.theme)
        self.status_pill.setToolTip("点击快速切换深色 / 浅色模式")
        self.status_pill.clicked.connect(self._quick_toggle_dark_mode)

        self.settings_nav_btn = LiquidButton("⚙ 外观与设置", self.theme, variant="secondary", radius=12)
        self.settings_nav_btn.setFixedHeight(36)
        self.settings_nav_btn.setMinimumWidth(122)
        self.settings_nav_btn.clicked.connect(self._open_settings_page)

        header_layout.addWidget(self.status_pill)
        header_layout.addWidget(self.settings_nav_btn)

        layout.addWidget(self.header_card)

        # 内联提示横幅
        self.toast_label = QLabel("")
        self.toast_label.setObjectName("toastBanner")
        self.toast_label.setAlignment(Qt.AlignCenter)
        self.toast_label.setFixedHeight(32)
        self.toast_label.hide()
        layout.addWidget(self.toast_label)

        # ----------------------------------------------------
        # 2. 配置区域玻璃卡片
        # ----------------------------------------------------
        self.config_card = LiquidGlassCard(self.theme, radius=18, elevation=1.0)
        cfg_layout = QVBoxLayout(self.config_card)
        cfg_layout.setContentsMargins(22, 18, 22, 20)
        cfg_layout.setSpacing(14)

        cfg_top = QHBoxLayout()
        cfg_title = QLabel("测评连接与模型配置")
        cfg_title.setObjectName("sectionTitle")

        bank_count = self._get_bank_count()
        self.bank_badge = QLabel(f"本地题库已收录 {bank_count} 题")
        self.bank_badge.setObjectName("accentPill")

        cfg_top.addWidget(cfg_title)
        cfg_top.addStretch()
        cfg_top.addWidget(self.bank_badge)
        cfg_layout.addLayout(cfg_top)

        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(14)

        # DeepSeek API Key
        lbl_key = QLabel("DeepSeek API Key")
        lbl_key.setObjectName("fieldLabel")
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("请输入 sk- 开头的密钥（自动保存至 config.json）")
        self.api_key.setText(self._loaded_core_cfg.get("api_key", ""))

        # 内联显示/隐藏密钥图标动作
        self._key_visible = False
        self.toggle_key_action = QAction("👁", self.api_key)
        self.toggle_key_action.setToolTip("显示 / 隐藏 API Key")
        self.toggle_key_action.triggered.connect(self._toggle_api_key_visibility)
        self.api_key.addAction(self.toggle_key_action, QLineEdit.TrailingPosition)

        grid.addWidget(lbl_key, 0, 0)
        grid.addWidget(self.api_key, 0, 1, 1, 3)

        # 模型名称
        lbl_model = QLabel("模型名称")
        lbl_model.setObjectName("fieldLabel")
        self.model = QLineEdit(self._loaded_core_cfg.get("model", "deepseek-flash"))
        self.model.setPlaceholderText("默认 deepseek-flash")

        # Edge CDP 端口
        lbl_port = QLabel("Edge CDP 端口")
        lbl_port.setObjectName("fieldLabel")
        self.port = QLineEdit(self._loaded_core_cfg.get("port", "9222"))
        self.port.setPlaceholderText("9222")

        # 每题延迟
        lbl_delay = QLabel("每题延迟（秒）")
        lbl_delay.setObjectName("fieldLabel")
        self.delay = QLineEdit(self._loaded_core_cfg.get("delay", "2"))
        self.delay.setPlaceholderText("2")

        grid.addWidget(lbl_model, 1, 0)
        grid.addWidget(self.model, 1, 1)
        grid.addWidget(lbl_port, 1, 2)
        grid.addWidget(self.port, 1, 3)

        grid.addWidget(lbl_delay, 2, 0)
        grid.addWidget(self.delay, 2, 1)

        # 模型快捷切换小胶囊（官方 Flash 与 Pro 系列）
        quick_model_box = QHBoxLayout()
        quick_model_box.setSpacing(8)
        quick_hint = QLabel("常用模型：")
        quick_hint.setObjectName("mutedText")
        btn_flash = LiquidButton("deepseek-flash", self.theme, variant="ghost", radius=8)
        btn_flash.setFixedHeight(28)
        btn_flash.clicked.connect(lambda: self._set_model_preset("deepseek-flash"))
        btn_pro = LiquidButton("deepseek-v4-pro", self.theme, variant="ghost", radius=8)
        btn_pro.setFixedHeight(28)
        btn_pro.clicked.connect(lambda: self._set_model_preset("deepseek-v4-pro"))
        quick_model_box.addWidget(quick_hint)
        quick_model_box.addWidget(btn_flash)
        quick_model_box.addWidget(btn_pro)
        quick_model_box.addStretch()
        grid.addLayout(quick_model_box, 2, 2, 1, 2)

        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(3, 2)
        cfg_layout.addLayout(grid)

        layout.addWidget(self.config_card)

        # ----------------------------------------------------
        # 3. 操作控制区域
        # ----------------------------------------------------
        action_row = QHBoxLayout()
        action_row.setSpacing(14)

        self.edge_button = LiquidButton("🌐 启动 Edge（CDP）", self.theme, variant="secondary", radius=14)
        self.edge_button.setMinimumHeight(46)
        self.edge_button.setMinimumWidth(175)
        self.edge_button.clicked.connect(self.start_edge)

        self.start_button = LiquidButton("▶ 开始自动测评", self.theme, variant="primary", radius=14)
        self.start_button.setMinimumHeight(46)
        self.start_button.clicked.connect(self.start_worker)

        self.stop_button = LiquidButton("■ 停止测评", self.theme, variant="danger", radius=14)
        self.stop_button.setMinimumHeight(46)
        self.stop_button.setMinimumWidth(150)
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_worker)

        action_row.addWidget(self.edge_button)
        action_row.addWidget(self.start_button, 1)
        action_row.addWidget(self.stop_button)

        layout.addLayout(action_row)

        # ----------------------------------------------------
        # 4. 独立玻璃运行日志面板
        # ----------------------------------------------------
        self.log_card = LiquidGlassCard(self.theme, radius=18, elevation=1.0)
        log_layout = QVBoxLayout(self.log_card)
        log_layout.setContentsMargins(22, 16, 22, 18)
        log_layout.setSpacing(10)

        log_header = QHBoxLayout()
        log_title = QLabel("实时运行日志")
        log_title.setObjectName("sectionTitle")

        self.run_state_label = QLabel("● 待命就绪")
        self.run_state_label.setObjectName("mutedText")

        self.clear_log_btn = LiquidButton("清空日志", self.theme, variant="ghost", radius=9)
        self.clear_log_btn.setFixedHeight(30)

        self.log_box = QTextEdit()
        self.log_box.setObjectName("liquidLogBox")
        self.log_box.setReadOnly(True)
        self.log_box.setPlaceholderText("点击「启动 Edge（CDP）」并进入足下测评页面后，点击「开始自动测评」即可在此查看实时日志……")
        self.clear_log_btn.clicked.connect(self.log_box.clear)

        log_header.addWidget(log_title)
        log_header.addSpacing(10)
        log_header.addWidget(self.run_state_label)
        log_header.addStretch()
        log_header.addWidget(self.clear_log_btn)

        log_layout.addLayout(log_header)
        log_layout.addWidget(self.log_box, 1)

        layout.addWidget(self.log_card, 1)

        # 自动保存核心参数
        self.api_key.editingFinished.connect(self._save_all_config)
        self.model.editingFinished.connect(self._save_all_config)
        self.port.editingFinished.connect(self._save_all_config)
        self.delay.editingFinished.connect(self._save_all_config)

        return page

    # ========================================================
    # 构建独立外观与设置页面 (Page 1 - 全屏独立视图)
    # ========================================================

    def _create_settings_page(self) -> QWidget:
        wrapper = QWidget()
        wrapper.setObjectName("transparentPage")
        outer = QVBoxLayout(wrapper)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(14)

        # ----------------------------------------------------
        # 独立设置页顶部导航栏
        # ----------------------------------------------------
        settings_header = LiquidGlassCard(self.theme, radius=18, elevation=0.9)
        sh_layout = QHBoxLayout(settings_header)
        sh_layout.setContentsMargins(20, 14, 20, 14)
        sh_layout.setSpacing(14)

        self.settings_badge = QLabel("⚙")
        self.settings_badge.setObjectName("logoBadge")
        self.settings_badge.setFixedSize(42, 42)
        self.settings_badge.setAlignment(Qt.AlignCenter)

        sh_title_col = QVBoxLayout()
        sh_title_col.setSpacing(2)
        sh_title = QLabel("外观与个性化设置")
        sh_title.setObjectName("appTitle")
        sh_sub = QLabel("即时预览背景图片、玻璃通透度与主题色彩，点击「应用并保存设置」永久生效")
        sh_sub.setObjectName("appSubtitle")
        sh_title_col.addWidget(sh_title)
        sh_title_col.addWidget(sh_sub)

        self.settings_status_pill = StatusPill(self.theme)
        self.settings_status_pill.setToolTip("点击快速切换深色 / 浅色模式")
        self.settings_status_pill.clicked.connect(lambda: self._preview_set_dark_mode(not self.theme.is_dark))

        self.back_home_btn = LiquidButton("← 返回主页", self.theme, variant="secondary", radius=12)
        self.back_home_btn.setFixedHeight(36)
        self.back_home_btn.setMinimumWidth(116)
        self.back_home_btn.clicked.connect(self._cancel_settings_and_return)

        sh_layout.addWidget(self.settings_badge)
        sh_layout.addLayout(sh_title_col)
        sh_layout.addStretch()
        sh_layout.addWidget(self.settings_status_pill)
        sh_layout.addWidget(self.back_home_btn)
        outer.addWidget(settings_header)

        # 设置页专用提示横幅
        self.settings_toast_label = QLabel("")
        self.settings_toast_label.setObjectName("toastBanner")
        self.settings_toast_label.setAlignment(Qt.AlignCenter)
        self.settings_toast_label.setFixedHeight(32)
        self.settings_toast_label.hide()
        outer.addWidget(self.settings_toast_label)

        # ----------------------------------------------------
        # 滚动设置区（不使用 WA_TranslucentBackground，杜绝重影）
        # ----------------------------------------------------
        scroll = QScrollArea()
        scroll.setObjectName("transparentScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.viewport().setObjectName("transparentViewport")

        content = QWidget()
        content.setObjectName("transparentPage")
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 4, 0)
        body.setSpacing(14)

        # ----------------------------------------------------
        # 卡片 A：外观主题与深色/浅色模式（含 1、2 项）
        # ----------------------------------------------------
        card_mode = LiquidGlassCard(self.theme, radius=18, elevation=1.0)
        mode_layout = QVBoxLayout(card_mode)
        mode_layout.setContentsMargins(22, 18, 22, 18)
        mode_layout.setSpacing(12)

        mode_header = QHBoxLayout()
        lbl_appearance = QLabel("1. 外观主题与明暗模式")
        lbl_appearance.setObjectName("sectionTitle")
        self.appearance_summary = QLabel("Apple Liquid Glass · 实时预览已开启")
        self.appearance_summary.setObjectName("accentPill")
        mode_header.addWidget(lbl_appearance)
        mode_header.addStretch()
        mode_header.addWidget(self.appearance_summary)
        mode_layout.addLayout(mode_header)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(12)
        lbl_dm = QLabel("2. 深色 / 浅色模式：")
        lbl_dm.setObjectName("fieldLabel")

        self.dark_mode_btn = LiquidButton("🌙 深色模式", self.theme, variant="secondary", radius=11)
        self.dark_mode_btn.setFixedHeight(38)
        self.dark_mode_btn.setMinimumWidth(135)
        self.dark_mode_btn.clicked.connect(lambda: self._preview_set_dark_mode(True))

        self.light_mode_btn = LiquidButton("☀ 浅色模式", self.theme, variant="secondary", radius=11)
        self.light_mode_btn.setFixedHeight(38)
        self.light_mode_btn.setMinimumWidth(135)
        self.light_mode_btn.clicked.connect(lambda: self._preview_set_dark_mode(False))

        mode_row.addWidget(lbl_dm)
        mode_row.addWidget(self.dark_mode_btn)
        mode_row.addWidget(self.light_mode_btn)
        mode_row.addStretch()
        mode_layout.addLayout(mode_row)

        body.addWidget(card_mode)

        # ----------------------------------------------------
        # 卡片 B：主题色选择与自定义主题色（含 3、4 项）
        # ----------------------------------------------------
        card_color = LiquidGlassCard(self.theme, radius=18, elevation=1.0)
        color_layout = QVBoxLayout(card_color)
        color_layout.setContentsMargins(22, 18, 22, 18)
        color_layout.setSpacing(12)

        lbl_palette = QLabel("3. 内置主题色选择")
        lbl_palette.setObjectName("sectionTitle")
        color_layout.addWidget(lbl_palette)

        swatch_grid = QGridLayout()
        swatch_grid.setHorizontalSpacing(12)
        swatch_grid.setVerticalSpacing(10)
        self.swatch_buttons = []
        for idx, preset in enumerate(THEME_PRESETS):
            btn = ThemeSwatchButton(preset["name"], preset["hex"], self.theme)
            btn.clicked.connect(
                lambda checked=False, name=preset["name"]: self._preview_select_preset(name)
            )
            self.swatch_buttons.append(btn)
            swatch_grid.addWidget(btn, idx // 3, idx % 3)
        color_layout.addLayout(swatch_grid)

        custom_row = QHBoxLayout()
        custom_row.setSpacing(12)
        lbl_custom = QLabel("4. 自定义主题色：")
        lbl_custom.setObjectName("fieldLabel")

        self.custom_color_preview = QLabel("  #3B82F6  ")
        self.custom_color_preview.setObjectName("colorHexBadge")
        self.custom_color_preview.setFixedHeight(36)
        self.custom_color_preview.setAlignment(Qt.AlignCenter)

        self.pick_color_btn = LiquidButton("🎨 打开颜色选择器", self.theme, variant="secondary", radius=11)
        self.pick_color_btn.setFixedHeight(38)
        self.pick_color_btn.setMinimumWidth(160)
        self.pick_color_btn.clicked.connect(self._preview_pick_custom_color)

        custom_row.addWidget(lbl_custom)
        custom_row.addWidget(self.custom_color_preview)
        custom_row.addWidget(self.pick_color_btn)
        custom_row.addStretch()
        color_layout.addLayout(custom_row)

        body.addWidget(card_color)

        # ----------------------------------------------------
        # 卡片 C：自定义背景图片与液体玻璃质感滑块（含 5、6、7、8、9 项）
        # ----------------------------------------------------
        card_glass = LiquidGlassCard(self.theme, radius=18, elevation=1.0)
        glass_layout = QVBoxLayout(card_glass)
        glass_layout.setContentsMargins(22, 18, 22, 20)
        glass_layout.setSpacing(14)

        lbl_bg_sec = QLabel("5 & 6. 自定义背景图片")
        lbl_bg_sec.setObjectName("sectionTitle")
        glass_layout.addWidget(lbl_bg_sec)

        bg_row = QHBoxLayout()
        bg_row.setSpacing(12)

        self.bg_thumb = QLabel("默认渐变")
        self.bg_thumb.setObjectName("bgThumbBox")
        self.bg_thumb.setFixedSize(76, 46)
        self.bg_thumb.setAlignment(Qt.AlignCenter)

        self.bg_path_label = QLabel("当前使用：默认液体玻璃氛围背景")
        self.bg_path_label.setObjectName("mutedText")
        self.bg_path_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        self.choose_bg_btn = LiquidButton("🖼 选择背景图片", self.theme, variant="secondary", radius=11)
        self.choose_bg_btn.setFixedHeight(38)
        self.choose_bg_btn.setMinimumWidth(145)
        self.choose_bg_btn.clicked.connect(self._preview_choose_background)

        self.clear_bg_btn = LiquidButton("✕ 清除背景", self.theme, variant="ghost", radius=11)
        self.clear_bg_btn.setFixedHeight(38)
        self.clear_bg_btn.setMinimumWidth(105)
        self.clear_bg_btn.clicked.connect(self._preview_clear_background)

        bg_row.addWidget(self.bg_thumb)
        bg_row.addWidget(self.bg_path_label, 1)
        bg_row.addWidget(self.choose_bg_btn)
        bg_row.addWidget(self.clear_bg_btn)
        glass_layout.addLayout(bg_row)

        # 滑块网格：7. 背景遮罩强度 / 8. 玻璃透明度 / 9. 背景模糊程度
        sliders_grid = QGridLayout()
        sliders_grid.setHorizontalSpacing(14)
        sliders_grid.setVerticalSpacing(12)

        # 7. 背景遮罩强度
        lbl_ov = QLabel("7. 背景遮罩强度")
        lbl_ov.setObjectName("fieldLabel")
        self.overlay_slider = QSlider(Qt.Horizontal)
        self.overlay_slider.setRange(0, 85)
        self.overlay_val_label = QLabel("28%")
        self.overlay_val_label.setObjectName("sliderValueLabel")
        self.overlay_val_label.setFixedWidth(48)
        self.overlay_val_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.overlay_slider.valueChanged.connect(self._preview_overlay_changed)

        sliders_grid.addWidget(lbl_ov, 0, 0)
        sliders_grid.addWidget(self.overlay_slider, 0, 1)
        sliders_grid.addWidget(self.overlay_val_label, 0, 2)

        # 8. 玻璃透明度
        lbl_gl = QLabel("8. 玻璃透明度")
        lbl_gl.setObjectName("fieldLabel")
        self.glass_slider = QSlider(Qt.Horizontal)
        self.glass_slider.setRange(20, 92)
        self.glass_val_label = QLabel("58%")
        self.glass_val_label.setObjectName("sliderValueLabel")
        self.glass_val_label.setFixedWidth(48)
        self.glass_val_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.glass_slider.valueChanged.connect(self._preview_glass_changed)

        sliders_grid.addWidget(lbl_gl, 1, 0)
        sliders_grid.addWidget(self.glass_slider, 1, 1)
        sliders_grid.addWidget(self.glass_val_label, 1, 2)

        # 9. 背景模糊程度
        lbl_bl = QLabel("9. 背景模糊程度")
        lbl_bl.setObjectName("fieldLabel")
        self.blur_slider = QSlider(Qt.Horizontal)
        self.blur_slider.setRange(0, 40)
        self.blur_val_label = QLabel("8 px")
        self.blur_val_label.setObjectName("sliderValueLabel")
        self.blur_val_label.setFixedWidth(48)
        self.blur_val_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.blur_slider.valueChanged.connect(self._preview_blur_changed)

        sliders_grid.addWidget(lbl_bl, 2, 0)
        sliders_grid.addWidget(self.blur_slider, 2, 1)
        sliders_grid.addWidget(self.blur_val_label, 2, 2)

        glass_layout.addLayout(sliders_grid)
        body.addWidget(card_glass)
        body.addStretch()

        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        # ----------------------------------------------------
        # 底部操作栏：恢复默认 / 取消 / 应用并保存
        # ----------------------------------------------------
        footer_row = QHBoxLayout()
        footer_row.setSpacing(12)

        self.reset_ui_btn = LiquidButton("↺ 恢复默认外观", self.theme, variant="ghost", radius=12)
        self.reset_ui_btn.setMinimumHeight(42)
        self.reset_ui_btn.setMinimumWidth(140)
        self.reset_ui_btn.clicked.connect(self._preview_reset_defaults)

        self.cancel_ui_btn = LiquidButton("取消并返回", self.theme, variant="secondary", radius=12)
        self.cancel_ui_btn.setMinimumHeight(42)
        self.cancel_ui_btn.setMinimumWidth(130)
        self.cancel_ui_btn.clicked.connect(self._cancel_settings_and_return)

        self.apply_ui_btn = LiquidButton("✓ 应用并保存设置", self.theme, variant="primary", radius=12)
        self.apply_ui_btn.setMinimumHeight(42)
        self.apply_ui_btn.setMinimumWidth(175)
        self.apply_ui_btn.clicked.connect(self._apply_settings_and_return)

        footer_row.addWidget(self.reset_ui_btn)
        footer_row.addStretch()
        footer_row.addWidget(self.cancel_ui_btn)
        footer_row.addWidget(self.apply_ui_btn)

        outer.addLayout(footer_row)
        return wrapper

    # ========================================================
    # 窗口背景绘制（全屏铺满 + 自适应缩放 + 模糊遮罩缓存）
    # ========================================================

    def paintEvent(self, event):
        painter = QPainter(self)
        self.bg_renderer.render_background(painter, QRectF(self.rect()), self.theme)

    # ========================================================
    # 动态样式同步（驱动输入框焦点、滑块、滚动条、高亮文字）
    # ========================================================

    def _apply_dynamic_styles(self):
        is_dark = self.theme.is_dark
        primary = self.theme.primary_color
        p_hex = primary.name()
        p_hover = primary.lighter(115).name()

        text_main = "#F8FAFC" if is_dark else "#0F172A"
        text_sub = "#CBD5E1" if is_dark else "#475569"
        text_muted = "#94A3B8" if is_dark else "#64748B"

        input_bg = "rgba(15, 23, 42, 145)" if is_dark else "rgba(255, 255, 255, 195)"
        input_border = "rgba(255, 255, 255, 42)" if is_dark else "rgba(15, 23, 42, 32)"
        log_bg = "rgba(9, 14, 26, 130)" if is_dark else "rgba(255, 255, 255, 165)"
        groove_bg = "rgba(255, 255, 255, 36)" if is_dark else "rgba(15, 23, 42, 28)"
        pill_bg = f"rgba({primary.red()}, {primary.green()}, {primary.blue()}, 38)"

        self.setStyleSheet(f"""
            QWidget {{
                font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", sans-serif;
                color: {text_main};
            }}
            QWidget#transparentPage, QScrollArea#transparentScroll, QWidget#transparentViewport {{
                background: transparent;
            }}
            QLabel#logoBadge {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 {p_hover}, stop:1 {p_hex});
                color: #FFFFFF;
                border-radius: 13px;
                font-size: 19px;
                font-weight: 700;
            }}
            QLabel#appTitle {{
                color: {text_main};
                font-size: 18px;
                font-weight: 700;
            }}
            QLabel#appSubtitle {{
                color: {text_muted};
                font-size: 12px;
            }}
            QLabel#sectionTitle {{
                color: {text_main};
                font-size: 14px;
                font-weight: 600;
            }}
            QLabel#fieldLabel {{
                color: {text_sub};
                font-size: 13px;
                font-weight: 500;
            }}
            QLabel#mutedText {{
                color: {text_muted};
                font-size: 12px;
            }}
            QLabel#accentPill {{
                background-color: {pill_bg};
                color: {p_hover if is_dark else p_hex};
                border: 1px solid rgba({primary.red()}, {primary.green()}, {primary.blue()}, 95);
                border-radius: 10px;
                padding: 3px 10px;
                font-size: 12px;
                font-weight: 600;
            }}
            QLabel#toastBanner {{
                background-color: {pill_bg};
                color: {text_main};
                border: 1px solid {p_hex};
                border-radius: 10px;
                font-size: 12px;
                font-weight: 600;
            }}
            QLabel#sliderValueLabel {{
                color: {p_hover if is_dark else p_hex};
                font-size: 13px;
                font-weight: 700;
            }}
            QLabel#colorHexBadge {{
                background-color: {input_bg};
                border: 1px solid {input_border};
                border-radius: 10px;
                padding: 0 12px;
                font-family: "Consolas", monospace;
                font-size: 13px;
                font-weight: 600;
            }}
            QLabel#bgThumbBox {{
                background-color: {input_bg};
                border: 1px solid {input_border};
                border-radius: 10px;
                color: {text_muted};
                font-size: 11px;
            }}
            QLineEdit {{
                background-color: {input_bg};
                color: {text_main};
                border: 1.2px solid {input_border};
                border-radius: 12px;
                padding: 9px 13px;
                font-size: 13px;
                selection-background-color: {p_hex};
                selection-color: #FFFFFF;
            }}
            QLineEdit:hover {{
                border: 1.2px solid rgba({primary.red()}, {primary.green()}, {primary.blue()}, 125);
            }}
            QLineEdit:focus {{
                border: 1.6px solid {p_hex};
            }}
            QTextEdit#liquidLogBox {{
                background-color: {log_bg};
                color: {text_main};
                border: 1px solid {input_border};
                border-radius: 13px;
                padding: 12px;
                font-family: "Consolas", "Microsoft YaHei UI", monospace;
                font-size: 13px;
                selection-background-color: {p_hex};
                selection-color: #FFFFFF;
            }}
            QSlider::groove:horizontal {{
                height: 6px;
                background: {groove_bg};
                border-radius: 3px;
            }}
            QSlider::sub-page:horizontal {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {p_hex}, stop:1 {p_hover});
                border-radius: 3px;
            }}
            QSlider::handle:horizontal {{
                background: #FFFFFF;
                border: 2.5px solid {p_hex};
                width: 16px;
                height: 16px;
                margin: -6px 0;
                border-radius: 9px;
            }}
            QSlider::handle:horizontal:hover {{
                background: {p_hover};
                border: 2.5px solid #FFFFFF;
            }}
            QScrollBar:vertical {{
                background: transparent;
                width: 7px;
                margin: 4px 1px 4px 1px;
            }}
            QScrollBar::handle:vertical {{
                background: rgba(148, 163, 184, 95);
                border-radius: 3px;
                min-height: 28px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: {p_hex};
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: transparent;
                height: 0px;
            }}
        """)

        self._sync_settings_controls_state()
        self.status_pill.update()
        if hasattr(self, "settings_status_pill"):
            self.settings_status_pill.update()
        self.update()

    def _sync_settings_controls_state(self):
        """同步设置页所有控件的选中状态与数值显示。"""
        if not hasattr(self, "dark_mode_btn"):
            return

        is_dark = self.theme.is_dark
        self.dark_mode_btn.variant = "primary" if is_dark else "secondary"
        self.light_mode_btn.variant = "primary" if not is_dark else "secondary"
        self.dark_mode_btn.update()
        self.light_mode_btn.update()

        use_custom = self.theme.settings["use_custom_color"]
        active_preset = self.theme.settings["theme_preset"]
        for btn in self.swatch_buttons:
            btn.set_selected((not use_custom) and (btn.preset_name == active_preset))

        custom_hex = QColor(self.theme.settings["custom_color"]).name().upper()
        self.custom_color_preview.setText(f"  {custom_hex}  ")
        self.pick_color_btn.variant = "primary" if use_custom else "secondary"
        self.pick_color_btn.update()

        self.appearance_summary.setText(
            f"{'深色模式' if is_dark else '浅色模式'} · {self.theme.accent_label}"
        )

        # 阻塞信号以更新滑块刻度
        self.overlay_slider.blockSignals(True)
        self.overlay_slider.setValue(self.theme.settings["overlay_opacity"])
        self.overlay_slider.blockSignals(False)
        self.overlay_val_label.setText(f"{self.theme.settings['overlay_opacity']}%")

        self.glass_slider.blockSignals(True)
        self.glass_slider.setValue(self.theme.settings["glass_opacity"])
        self.glass_slider.blockSignals(False)
        self.glass_val_label.setText(f"{self.theme.settings['glass_opacity']}%")

        self.blur_slider.blockSignals(True)
        self.blur_slider.setValue(self.theme.settings["blur_radius"])
        self.blur_slider.blockSignals(False)
        self.blur_val_label.setText(f"{self.theme.settings['blur_radius']} px")

        # 背景缩略图与路径显示
        bg = self.theme.settings.get("background_image", "")
        if bg and os.path.isfile(bg):
            pix = QPixmap(bg)
            if not pix.isNull():
                scaled = pix.scaled(74, 44, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                self.bg_thumb.setPixmap(scaled)
            self.bg_path_label.setText(f"当前背景：{os.path.basename(bg)}")
            self.clear_bg_btn.setEnabled(True)
        else:
            self.bg_thumb.setPixmap(QPixmap())
            self.bg_thumb.setText("默认渐变")
            self.bg_path_label.setText("当前使用：默认液体玻璃氛围背景")
            self.clear_bg_btn.setEnabled(False)

    # ========================================================
    # 设置页面交互与即时预览逻辑
    # ========================================================

    def _open_settings_page(self):
        if self.stack.currentIndex() == 0:
            self._saved_ui_snapshot = dict(self.theme.settings)
            self._pending_temp_bg_files.clear()
            self._sync_settings_controls_state()
            self.stack.slide_to_index(1)

    def _quick_toggle_dark_mode(self):
        self.theme.settings["dark_mode"] = not self.theme.is_dark
        self._saved_ui_snapshot = dict(self.theme.settings)
        self._apply_dynamic_styles()
        self._save_all_config()

    def _preview_set_dark_mode(self, is_dark: bool):
        self.theme.settings["dark_mode"] = is_dark
        self._apply_dynamic_styles()

    def _preview_select_preset(self, preset_name: str):
        self.theme.settings["theme_preset"] = preset_name
        self.theme.settings["use_custom_color"] = False
        self._apply_dynamic_styles()

    def _preview_pick_custom_color(self):
        initial = QColor(self.theme.settings["custom_color"])
        color = QColorDialog.getColor(initial, self, "选择自定义主题色")
        if color.isValid():
            self.theme.settings["custom_color"] = color.name().upper()
            self.theme.settings["use_custom_color"] = True
            self._apply_dynamic_styles()

    def _preview_choose_background(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择背景图片",
            "",
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if not file_path or not os.path.isfile(file_path):
            return

        ext = os.path.splitext(file_path)[1].lower()
        if ext not in [".png", ".jpg", ".jpeg", ".webp", ".bmp"]:
            self._show_toast("不支持的图片格式，请选择 PNG/JPG/JPEG/WEBP/BMP。")
            return

        try:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            dest_name = f"bg_{stamp}{ext}"
            dest_path = os.path.join(ASSETS_DIR, dest_name)
            shutil.copy2(file_path, dest_path)
            self._pending_temp_bg_files.append(dest_path)

            self.theme.settings["background_image"] = dest_path
            # 若原先遮罩或模糊过高，自动调整至清晰通透的推荐参数以便立即看到图片效果
            if self.theme.settings.get("overlay_opacity", 28) > 45:
                self.theme.settings["overlay_opacity"] = 25
            if self.theme.settings.get("blur_radius", 8) > 15:
                self.theme.settings["blur_radius"] = 6

            self.bg_renderer.invalidate()
            self._apply_dynamic_styles()
            self._show_toast("背景图片已加载（即时预览中，点击「应用并保存设置」生效）")
        except Exception as e:
            self._show_toast(f"复制背景图片失败：{e}")

    def _preview_clear_background(self):
        self.theme.settings["background_image"] = ""
        self.bg_renderer.invalidate()
        self._apply_dynamic_styles()

    def _preview_overlay_changed(self, value: int):
        self.theme.settings["overlay_opacity"] = int(value)
        self.overlay_val_label.setText(f"{value}%")
        self.update()

    def _preview_glass_changed(self, value: int):
        self.theme.settings["glass_opacity"] = int(value)
        self.glass_val_label.setText(f"{value}%")
        self.update()

    def _preview_blur_changed(self, value: int):
        self.theme.settings["blur_radius"] = int(value)
        self.blur_val_label.setText(f"{value} px")
        self.update()

    def _preview_reset_defaults(self):
        self.theme.settings = dict(DEFAULT_UI_SETTINGS)
        self.bg_renderer.invalidate()
        self._apply_dynamic_styles()
        self._show_toast("已恢复默认外观预览")

    def _cancel_settings_and_return(self):
        # 清理本次未保存却新复制的临时背景文件
        saved_bg = self._saved_ui_snapshot.get("background_image", "")
        for tmp_path in self._pending_temp_bg_files:
            if tmp_path != saved_bg and os.path.isfile(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
        self._pending_temp_bg_files.clear()

        self.theme.settings = dict(self._saved_ui_snapshot)
        self.bg_renderer.invalidate()
        self._apply_dynamic_styles()
        self.stack.slide_to_index(0)

    def _apply_settings_and_return(self):
        old_bg = self._saved_ui_snapshot.get("background_image", "")
        new_bg = self.theme.settings.get("background_image", "")

        # 清理旧的不再使用的资源背景文件
        if old_bg and old_bg != new_bg and os.path.isfile(old_bg):
            try:
                if os.path.abspath(os.path.dirname(old_bg)) == os.path.abspath(ASSETS_DIR):
                    os.remove(old_bg)
            except OSError:
                pass
        for tmp_path in self._pending_temp_bg_files:
            if tmp_path != new_bg and os.path.isfile(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
        self._pending_temp_bg_files.clear()

        self._saved_ui_snapshot = dict(self.theme.settings)
        self._save_all_config()
        self.stack.slide_to_index(0)
        self._show_toast("✓ 外观与主题设置已保存")

    # ========================================================
    # 配置读取与持久化（完全兼容旧版 config.json）
    # ========================================================

    def _load_all_config(self):
        self._loaded_core_cfg = {
            "api_key": "",
            "model": "deepseek-flash",
            "port": "9222",
            "delay": "2",
        }
        if not os.path.exists(CONFIG_FILE):
            return
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            if isinstance(cfg, dict):
                if cfg.get("api_key") is not None:
                    self._loaded_core_cfg["api_key"] = str(cfg["api_key"])
                if cfg.get("model"):
                    loaded_model = str(cfg["model"])
                    if loaded_model == "deepseek-chat":
                        loaded_model = "deepseek-flash"
                    elif loaded_model == "deepseek-reasoner":
                        loaded_model = "deepseek-v4-pro"
                    self._loaded_core_cfg["model"] = loaded_model
                if cfg.get("port"):
                    self._loaded_core_cfg["port"] = str(cfg["port"])
                if cfg.get("delay"):
                    self._loaded_core_cfg["delay"] = str(cfg["delay"])
                if isinstance(cfg.get("ui"), dict):
                    self.theme.load_from_dict(cfg["ui"])
        except Exception:
            # 旧版或异常配置文件容错，保证程序正常启动
            pass

        self._saved_ui_snapshot = dict(self.theme.settings)

    def _save_all_config(self):
        # 若当前正在设置页未点击应用，保存核心业务配置时保留已应用的 UI 快照
        ui_to_save = (
            self.theme.export_dict()
            if self.stack.currentIndex() == 0
            else self._export_snapshot_dict()
        )
        cfg = {
            "api_key": self.api_key.text().strip(),
            "model": self.model.text().strip() or "deepseek-flash",
            "port": self.port.text().strip() or "9222",
            "delay": self.delay.text().strip() or "2",
            "ui": ui_to_save,
        }
        temp_file = CONFIG_FILE + ".tmp"
        try:
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            os.replace(temp_file, CONFIG_FILE)
        except Exception as e:
            self.append_log(f"保存本地配置失败：{e}")

    def _export_snapshot_dict(self):
        temp_engine = ThemeEngine()
        temp_engine.settings = dict(self._saved_ui_snapshot)
        return temp_engine.export_dict()

    def closeEvent(self, event):
        self._save_all_config()
        super().closeEvent(event)

    # ========================================================
    # 辅助交互方法
    # ========================================================

    def _toggle_api_key_visibility(self):
        self._key_visible = not self._key_visible
        self.api_key.setEchoMode(
            QLineEdit.Normal if self._key_visible else QLineEdit.Password
        )

    def _set_model_preset(self, model_name: str):
        self.model.setText(model_name)
        self._save_all_config()
        self._show_toast(f"模型已切换为 {model_name}")

    def _get_bank_count(self) -> int:
        try:
            if os.path.exists(BANK_FILE):
                with open(BANK_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    return len(data)
        except Exception:
            pass
        return 0

    def _show_toast(self, message: str):
        target = (
            self.settings_toast_label
            if hasattr(self, "stack") and self.stack.currentIndex() == 1
            else self.toast_label
        )
        target.setText(message)
        target.show()
        QTimer.singleShot(2800, target.hide)

    # ========================================================
    # 原有控制动作（启动 Edge、启动 Worker、停止 Worker、日志输出）
    # ========================================================

    def start_edge(self):
        try:
            port = int(self.port.text().strip() or "9222")
            started, message = launch_edge_cdp(port)
            self.append_log(message)
            if started:
                self.append_log(
                    "请在新打开的 Edge 中登录并进入测评页面，"
                    "然后点击“开始自动测评”。"
                )
        except Exception as e:
            self.append_log(f"启动 Edge 失败：{e}")

    def start_worker(self):
        if self.worker and self.worker.isRunning():
            return

        api_key = self.api_key.text().strip()
        model = self.model.text().strip()
        port = self.port.text().strip()
        delay = self.delay.text().strip()

        try:
            port_number = int(port or "9222")
            if not (1 <= port_number <= 65535):
                raise ValueError
        except ValueError:
            self.append_log("端口必须是 1-65535 之间的整数。")
            return

        self._save_all_config()

        self.log_box.clear()
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.run_state_label.setText("● 自动测评运行中")

        self.worker = Worker(api_key, model, port, delay)
        self.worker.log.connect(self.append_log)
        self.worker.finished.connect(self.worker_finished)
        self.worker.start()

    def stop_worker(self):
        if self.worker:
            self.worker.stop()
            self.run_state_label.setText("● 正在停止……")

    def worker_finished(self):
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.run_state_label.setText("● 待命就绪")
        self.bank_badge.setText(f"本地题库已收录 {self._get_bank_count()} 题")
        self.append_log("================================")
        self.append_log("任务结束")
        self.append_log("================================")

    def append_log(self, text):
        self.log_box.append(text)


# ============================================================
# 程序入口（保持原有启动方式不变）
# ============================================================

def main():
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()