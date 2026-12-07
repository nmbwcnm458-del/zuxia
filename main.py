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
    QLabel,
    QLineEdit,
    QPushButton,
    QTextEdit,
)

from PySide6.QtCore import QThread, Signal

from playwright.sync_api import sync_playwright


# ============================================================
# 配置
# ============================================================

DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"

BASE_DIR = os.path.dirname(
    os.path.abspath(sys.argv[0])
)

BANK_FILE = os.path.join(
    BASE_DIR,
    "question_bank.json"
)


# Edge CDP 启动配置
EDGE_PROFILE_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA", BASE_DIR),
    "DeepSeekZuxiaAuto",
    "EdgeProfile"
)


def find_edge_executable():
    """查找 Microsoft Edge 程序路径。"""
    candidates = [
        os.path.join(
            os.environ.get("PROGRAMFILES(X86)", r"C:\\Program Files (x86)"),
            "Microsoft", "Edge", "Application", "msedge.exe"
        ),
        os.path.join(
            os.environ.get("PROGRAMFILES", r"C:\\Program Files"),
            "Microsoft", "Edge", "Application", "msedge.exe"
        ),
        os.path.join(
            os.environ.get("LOCALAPPDATA", ""),
            "Microsoft", "Edge", "Application", "msedge.exe"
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
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    )

    # 最多等待约 10 秒，确认 CDP 端口启动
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
# 文本标准化
# ============================================================

def normalize_text(text):
    if not text:
        return ""

    text = str(text)

    # 去掉空白
    text = re.sub(
        r"\s+",
        "",
        text
    )

    # 去掉常见标点
    text = re.sub(
        r"[，。！？、；：,.!?;:\"'“”‘’（）()【】\[\]{}<>《》]",
        "",
        text
    )

    return text.lower()


# ============================================================
# 本地题库
# ============================================================

class QuestionBank:

    def __init__(self, filename):

        self.filename = filename

        self.data = []

        self.load()

    # --------------------------------------------------------

    def load(self):

        if not os.path.exists(
            self.filename
        ):

            self.data = []

            return

        try:

            with open(
                self.filename,
                "r",
                encoding="utf-8"
            ) as f:

                data = json.load(f)

            if isinstance(
                data,
                list
            ):

                self.data = data

            else:

                self.data = []

        except Exception:

            self.data = []

    # --------------------------------------------------------

    def save(self):

        temp_file = (
            self.filename
            + ".tmp"
        )

        try:

            with open(
                temp_file,
                "w",
                encoding="utf-8"
            ) as f:

                json.dump(
                    self.data,
                    f,
                    ensure_ascii=False,
                    indent=2
                )

            os.replace(
                temp_file,
                self.filename
            )

        except Exception as e:

            print(
                "题库保存失败：",
                e
            )

    # --------------------------------------------------------

    def find(self, question):

        target = normalize_text(
            question
        )

        if not target:

            return None

        # 精确匹配
        for item in self.data:

            old_question = normalize_text(
                item.get(
                    "question",
                    ""
                )
            )

            if old_question == target:

                return item

        # 简单模糊匹配
        for item in self.data:

            old_question = normalize_text(
                item.get(
                    "question",
                    ""
                )
            )

            if not old_question:

                continue

            if (
                len(target) >= 12
                and len(old_question) >= 12
            ):

                if (
                    target in old_question
                    or
                    old_question in target
                ):

                    return item

        return None

    # --------------------------------------------------------

    def add(
        self,
        question,
        answers,
        source="DeepSeek"
    ):

        now = datetime.now().isoformat(
            timespec="seconds"
        )

        existing = self.find(
            question
        )

        if existing:

            existing["answers"] = answers

            existing["last_seen"] = now

            existing["count"] = (
                existing.get(
                    "count",
                    1
                )
                + 1
            )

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
# 工作线程
# ============================================================

class Worker(QThread):

    log = Signal(str)

    def __init__(
        self,
        api_key,
        model,
        port,
        delay
    ):

        super().__init__()

        self.api_key = (
            api_key.strip()
        )

        self.model = (
            model.strip()
            or "deepseek-flash"
        )

        self.port = (
            port.strip()
            or "9222"
        )

        try:

            self.delay = float(
                delay
            )

        except Exception:

            self.delay = 2.0

        self.stop_flag = False

        self.bank = QuestionBank(
            BANK_FILE
        )

    # ========================================================
    # 停止
    # ========================================================

    def stop(self):

        self.stop_flag = True

        self.log.emit(
            "正在停止……"
        )

    # ========================================================
    # DeepSeek
    # ========================================================

    def ask_deepseek(
        self,
        question,
        options
    ):

        if not self.api_key:

            raise RuntimeError(
                "没有填写 DeepSeek API Key"
            )

        option_text = "\n".join(
            [
                f"{letter}. {text}"
                for letter, text
                in options.items()
            ]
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
            "Authorization":
                f"Bearer {self.api_key}",

            "Content-Type":
                "application/json",
        }

        payload = {

            "model":
                self.model,

            "messages": [

                {
                    "role":
                        "system",

                    "content":
                        "你是严谨的计算机课程选择题解答助手。"
                },

                {
                    "role":
                        "user",

                    "content":
                        prompt
                }

            ],

            "temperature":
                0,

            "response_format":
                {
                    "type":
                        "json_object"
                }
        }

        response = requests.post(
            DEEPSEEK_URL,
            headers=headers,
            json=payload,
            timeout=60
        )

        if response.status_code != 200:

            raise RuntimeError(
                "DeepSeek HTTP "
                f"{response.status_code}: "
                f"{response.text[:500]}"
            )

        data = response.json()

        content = (
            data
            .get(
                "choices",
                [{}]
            )[0]
            .get(
                "message",
                {}
            )
            .get(
                "content",
                ""
            )
        )

        if not content:

            raise RuntimeError(
                "DeepSeek 没有返回答案"
            )

        # 尝试直接解析 JSON
        try:

            result = json.loads(
                content
            )

        except Exception:

            # 如果模型带了多余内容
            match = re.search(
                r"\{.*\}",
                content,
                re.S
            )

            if not match:

                raise RuntimeError(
                    "无法解析 DeepSeek 返回："
                    + content
                )

            result = json.loads(
                match.group(0)
            )

        answers = result.get(
            "answers",
            []
        )

        if isinstance(
            answers,
            str
        ):

            answers = [
                answers
            ]

        answers = [
            str(x).upper().strip()
            for x in answers
            if str(x).upper().strip()
            in [
                "A",
                "B",
                "C",
                "D"
            ]
        ]

        # 去重
        answers = list(
            dict.fromkeys(
                answers
            )
        )

        if not answers:

            raise RuntimeError(
                "DeepSeek 返回了无效答案："
                + content
            )

        return answers

    # ========================================================
    # 检测测评是否完成
    # ========================================================

    def is_completed(
        self,
        page
    ):

        try:

            body_text = page.locator(
                "body"
            ).inner_text(
                timeout=3000
            )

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
    # 页面 DOM 来自用户提供的真实 HTML：
    # .el-menu-item.success = 已通过；.faild = 已失败；无状态类 = 未完成/未尝试
    # ========================================================

    def is_failure_page(self, page):
        try:
            text = page.locator("body").inner_text(timeout=2000)
            return any(word in text for word in ["考评失败", "测评失败", "很遗憾！错了", "很遗憾!错了"])
        except Exception:
            return False

    def click_next_uncompleted_course(self, page):
        """从课程目录选择下一个真正未尝试的课时。

        注意：失败结果页中，当前课时有时暂时只有 is-active，
        网站尚未把 faild 状态写入 DOM。此时不能把当前课时再次当作待选项。
        """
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
                try:
                    name = item.locator("span.default").inner_text(timeout=1000).strip()
                except Exception:
                    name = item.inner_text(timeout=1000).strip()

                if "success" in cls:
                    passed += 1
                elif "faild" in cls:
                    failed.append(name)
                elif "is-active" in cls or "menu-active" in cls:
                    # 当前课时即使暂时没有 faild，也不能再次选择。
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
                    self.log.emit("⚠ 当前没有其他未尝试课时，失败课时不会被算作完成：" + "、".join(failed[:8]))
                else:
                    self.log.emit("🎉 右侧目录所有课时均已通过，任务完成。")
                return False

            index, name = pending[0]
            item = items.nth(index)

            # 找到所属章节；章节折叠时先展开。
            chapter = item.locator("xpath=ancestor::li[contains(@class,'el-submenu')][1]")
            submenu = chapter.locator(":scope > ul.el-menu")
            try:
                if not submenu.is_visible():
                    chapter.locator(":scope > .el-submenu__title").click(timeout=3000)
                    page.wait_for_timeout(300)
            except Exception as exc:
                self.log.emit(f"⚠ 展开课时所属章节时出现提示：{exc}")

            # 重新获取 locator，避免章节展开造成旧节点失效。
            item = page.locator(".course-menu li.el-menu-item").nth(index)
            item.scroll_into_view_if_needed(timeout=3000)
            item.click(timeout=5000)
            self.log.emit(f"→ 已点击下一个未尝试课时：{name}，等待页面切换……")

            # 确认菜单的活动课时确实切换，避免点击未生效后继续在失败页循环。
            switched = False
            for _ in range(12):
                if self.stop_flag:
                    return False
                page.wait_for_timeout(500)
                try:
                    active = page.locator(".course-menu li.el-menu-item.is-active, .course-menu li.el-menu-item.menu-active")
                    active_text = active.first.locator("span").first.inner_text(timeout=800).strip() if active.count() else ""
                    body = page.locator("body").inner_text(timeout=800)
                    if active_text == name and not any(k in body for k in ["考评失败", "测评失败", "很遗憾！错了", "很遗憾!错了"]):
                        switched = True
                        break
                    # 菜单状态已经切换到目标课时，即使失败结果区域暂时还在，也继续给页面加载时间。
                    if active_text == name and active_text != active_name:
                        switched = True
                        break
                except Exception:
                    continue

            if not switched:
                self.log.emit(f"⚠ 已点击“{name}”，但暂未确认页面切换；停止本轮，避免重复点击。")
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
                # 自动跳转可能落在课程详情页；若有“开始测评”按钮则继续点击。
                self.click_start_test(page)
                return True
        self.log.emit("⚠ 等待后成功页仍未自动跳转，程序停止，避免重复操作。")
        return False

    # ========================================================
    # 导出失败页面结构，供识别右侧课时目录使用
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

    def click_start_test(
        self,
        page
    ):

        try:

            self.log.emit(
                "正在查找“开始测评”按钮……"
            )

            start_clicked = False

            # ------------------------------------------------
            # 方法1：直接找文字
            # ------------------------------------------------

            try:

                elements = page.get_by_text(
                    "开始测评",
                    exact=True
                )

                count = elements.count()

                for i in range(count):

                    try:

                        element = elements.nth(
                            i
                        )

                        if element.is_visible():

                            element.click()

                            start_clicked = True

                            self.log.emit(
                                "✓ 已点击“开始测评”"
                            )

                            break

                    except Exception:

                        continue

            except Exception:

                pass

            # ------------------------------------------------
            # 方法2：按钮
            # ------------------------------------------------

            if not start_clicked:

                try:

                    elements = page.locator(
                        "button, a, "
                        "input[type='button'], "
                        "input[type='submit']"
                    )

                    count = elements.count()

                    for i in range(count):

                        try:

                            element = elements.nth(
                                i
                            )

                            if not element.is_visible():

                                continue

                            text = ""

                            try:

                                text = element.inner_text(
                                    timeout=1000
                                ).strip()

                            except Exception:

                                pass

                            value = (
                                element.get_attribute(
                                    "value"
                                )
                                or ""
                            )

                            if (
                                "开始测评"
                                in text
                                or
                                "开始测评"
                                in value
                            ):

                                element.click()

                                start_clicked = True

                                self.log.emit(
                                    "✓ 已点击“开始测评”"
                                )

                                break

                        except Exception:

                            continue

                except Exception:

                    pass

            # ------------------------------------------------
            # 没找到开始按钮
            # ------------------------------------------------

            if not start_clicked:

                self.log.emit(
                    "⚠ 没找到“开始测评”，"
                    "可能已经在答题页面。"
                )

                return

            # ------------------------------------------------
            # 等待确认弹窗
            # ------------------------------------------------

            time.sleep(1)

            self.log.emit(
                "正在检查“是否立即开始？”确认弹窗……"
            )

            confirm_clicked = False

            # ------------------------------------------------
            # 方法1：寻找“确定”
            # ------------------------------------------------

            try:

                elements = page.get_by_text(
                    "确定",
                    exact=True
                )

                count = elements.count()

                for i in range(count):

                    try:

                        element = elements.nth(
                            i
                        )

                        if element.is_visible():

                            element.click()

                            confirm_clicked = True

                            self.log.emit(
                                "✓ 已点击“确定”，"
                                "正式开始测评"
                            )

                            break

                    except Exception:

                        continue

            except Exception:

                pass

            # ------------------------------------------------
            # 方法2：按钮查找
            # ------------------------------------------------

            if not confirm_clicked:

                try:

                    elements = page.locator(
                        "button, a, "
                        "input[type='button'], "
                        "input[type='submit']"
                    )

                    count = elements.count()

                    for i in range(count):

                        try:

                            element = elements.nth(
                                i
                            )

                            if not element.is_visible():

                                continue

                            text = ""

                            try:

                                text = element.inner_text(
                                    timeout=1000
                                ).strip()

                            except Exception:

                                pass

                            value = (
                                element.get_attribute(
                                    "value"
                                )
                                or ""
                            )

                            if (
                                text == "确定"
                                or
                                value == "确定"
                            ):

                                element.click()

                                confirm_clicked = True

                                self.log.emit(
                                    "✓ 已点击确认按钮"
                                )

                                break

                        except Exception:

                            continue

                except Exception:

                    pass

            if not confirm_clicked:

                self.log.emit(
                    "⚠ 没检测到“确定”按钮，"
                    "可能没有确认弹窗。"
                )

            # 等页面真正进入题目
            time.sleep(2)

        except Exception as e:

            self.log.emit(
                "开始测评处理失败："
                + str(e)
            )

    # ========================================================
    # 提取当前题目
    # ========================================================

    def extract_question(
        self,
        page
    ):

        # ----------------------------------------------------
        # 首先检测完成页
        # ----------------------------------------------------

        if self.is_completed(
            page
        ):

            return None, {}

        # ----------------------------------------------------
        # 获取页面文字
        # ----------------------------------------------------

        try:

            body_text = page.locator(
                "body"
            ).inner_text(
                timeout=5000
            )

        except Exception:

            return None, {}

        if not body_text:

            return None, {}

        # ----------------------------------------------------
        # 防止完成页面
        # ----------------------------------------------------

        if (
            "恭喜你,本次考评成功"
            in body_text
            or
            "恭喜你，本次考评成功"
            in body_text
            or
            "本次考评成功"
            in body_text
        ):

            return None, {}

        # ----------------------------------------------------
        # 识别选项
        # ----------------------------------------------------

        options = {}

        # 常见元素
        try:

            elements = page.locator(
                "label, li, "
                "[class*='option'], "
                "[class*='answer'], "
                "[class*='choice']"
            )

            count = elements.count()

            for i in range(count):

                try:

                    element = elements.nth(
                        i
                    )

                    if not element.is_visible():

                        continue

                    text = element.inner_text(
                        timeout=1000
                    ).strip()

                    if not text:

                        continue

                    text = re.sub(
                        r"\s+",
                        " ",
                        text
                    )

                    match = re.match(
                        r"^\s*([A-D])[\.\、:：\)]\s*(.+)$",
                        text,
                        re.S
                    )

                    if match:

                        letter = (
                            match.group(1)
                            .upper()
                        )

                        content = (
                            match.group(2)
                            .strip()
                        )

                        if letter not in options:

                            options[letter] = content

                except Exception:

                    continue

        except Exception:

            pass

        # ----------------------------------------------------
        # 页面文字兜底识别选项
        # ----------------------------------------------------

        if len(options) < 2:

            pattern = re.compile(
                r"(?:^|\n)"
                r"\s*([A-D])[\.\、:：\)]\s*"
                r"(.+?)"
                r"(?=\n\s*[A-D][\.\、:：\)]|\Z)",
                re.S
            )

            matches = pattern.findall(
                body_text
            )

            for letter, content in matches:

                letter = letter.upper()

                content = re.sub(
                    r"\s+",
                    " ",
                    content
                ).strip()

                if letter not in options:

                    options[letter] = content

        # ----------------------------------------------------
        # 识别题目
        # ----------------------------------------------------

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

                elements = page.locator(
                    selector
                )

                count = elements.count()

                for i in range(count):

                    try:

                        element = elements.nth(
                            i
                        )

                        if not element.is_visible():

                            continue

                        text = element.inner_text(
                            timeout=1000
                        ).strip()

                        if len(text) < 5:

                            continue

                        text = re.sub(
                            r"\s+",
                            " ",
                            text
                        )

                        # 排除完成提示
                        if (
                            "恭喜你" in text
                            or
                            "考评成功" in text
                            or
                            "测评成功" in text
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

        # ----------------------------------------------------
        # 从页面文本兜底找题目
        # ----------------------------------------------------

        if not question:

            lines = [
                line.strip()
                for line
                in body_text.splitlines()
                if line.strip()
            ]

            for line in lines:

                if len(line) < 5:

                    continue

                # 排除 A-D 选项
                if re.match(
                    r"^[A-D][\.\、:：\)]",
                    line,
                    re.I
                ):

                    continue

                # 排除按钮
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

                # 排除完成信息
                if (
                    "恭喜你" in line
                    or
                    "考评成功" in line
                    or
                    "测评成功" in line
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

    def click_answers(
        self,
        page,
        answers,
        options
    ):

        clicked = []

        for answer in answers:

            answer = (
                answer.upper()
                .strip()
            )

            if answer not in [
                "A",
                "B",
                "C",
                "D"
            ]:

                continue

            found = False

            # ------------------------------------------------
            # 根据选项完整文字点击
            # ------------------------------------------------

            option_text = options.get(
                answer,
                ""
            )

            if option_text:

                try:

                    elements = page.get_by_text(
                        option_text,
                        exact=False
                    )

                    count = elements.count()

                    for i in range(count):

                        try:

                            element = elements.nth(
                                i
                            )

                            if element.is_visible():

                                element.click()

                                found = True

                                break

                        except Exception:

                            continue

                except Exception:

                    pass

            # ------------------------------------------------
            # 根据 A. / A、 / A: / A)
            # ------------------------------------------------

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

                        elements = page.get_by_text(
                            pattern,
                            exact=False
                        )

                        count = elements.count()

                        for i in range(count):

                            try:

                                element = elements.nth(
                                    i
                                )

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

            # ------------------------------------------------
            # XPath 兜底
            # ------------------------------------------------

            if not found:

                try:

                    xpath = (
                        "//*["
                        "starts-with("
                        "normalize-space(text()),"
                        f"'{answer}.'"
                        ") or "
                        "starts-with("
                        "normalize-space(text()),"
                        f"'{answer}、'"
                        ") or "
                        "starts-with("
                        "normalize-space(text()),"
                        f"'{answer}:'"
                        ") or "
                        "starts-with("
                        "normalize-space(text()),"
                        f"'{answer}：'"
                        ") or "
                        "starts-with("
                        "normalize-space(text()),"
                        f"'{answer})'"
                        ")"
                        "]"
                    )

                    elements = page.locator(
                        f"xpath={xpath}"
                    )

                    count = elements.count()

                    for i in range(count):

                        try:

                            element = elements.nth(
                                i
                            )

                            if element.is_visible():

                                element.click()

                                found = True

                                break

                        except Exception:

                            continue

                except Exception:

                    pass

            if found:

                clicked.append(
                    answer
                )

        return clicked

    # ========================================================
    # 点击下一题
    # ========================================================

    def click_next(
        self,
        page
    ):

        # ----------------------------------------------------
        # 直接找文字
        # ----------------------------------------------------

        candidates = [

            "下一题",

            "下一步",

            "下一题目",

        ]

        for text in candidates:

            try:

                elements = page.get_by_text(
                    text,
                    exact=True
                )

                count = elements.count()

                for i in range(count):

                    try:

                        element = elements.nth(
                            i
                        )

                        if element.is_visible():

                            element.click()

                            return True

                    except Exception:

                        continue

            except Exception:

                continue

        # ----------------------------------------------------
        # 按钮兜底
        # ----------------------------------------------------

        try:

            elements = page.locator(
                "button, a, "
                "input[type='button'], "
                "input[type='submit']"
            )

            count = elements.count()

            for i in range(count):

                try:

                    element = elements.nth(
                        i
                    )

                    if not element.is_visible():

                        continue

                    text = ""

                    try:

                        text = element.inner_text(
                            timeout=1000
                        ).strip()

                    except Exception:

                        pass

                    value = (
                        element.get_attribute(
                            "value"
                        )
                        or ""
                    )

                    if (
                        "下一题" in text
                        or
                        "下一步" in text
                        or
                        "下一题" in value
                        or
                        "下一步" in value
                    ):

                        element.click()

                        return True

                except Exception:

                    continue

        except Exception:

            pass

        return False

    # ========================================================
    # 主程序
    # ========================================================

    def run(self):

        self.log.emit(
            "================================"
        )

        self.log.emit(
            "DeepSeek 足下自动测评助手启动"
        )

        self.log.emit(
            "================================"
        )

        self.log.emit(
            f"题库位置：{BANK_FILE}"
        )

        with sync_playwright() as p:

            browser = None

            try:

                # ------------------------------------------------
                # 连接 Edge
                # ------------------------------------------------

                self.log.emit(
                    "正在连接 Edge CDP "
                    f"127.0.0.1:{self.port}……"
                )

                browser = p.chromium.connect_over_cdp(
                    f"http://127.0.0.1:{self.port}"
                )

                self.log.emit(
                    "✓ Edge CDP 连接成功"
                )

                # ------------------------------------------------
                # 找页面
                # ------------------------------------------------

                page = None

                for context in browser.contexts:

                    if not context.pages:

                        continue

                    # 优先寻找有标题的页面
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

                    raise RuntimeError(
                        "没有找到 Edge 中打开的页面。"
                    )

                self.log.emit(
                    f"当前页面：{page.url}"
                )

                # ------------------------------------------------
                # 自动开始测评（若当前停留在失败页，先从目录切换课时）
                # ------------------------------------------------

                if self.is_failure_page(page):
                    self.dump_failure_page(page)
                    if not self.click_next_uncompleted_course(page):
                        raise RuntimeError("当前失败页没有可继续的未完成课时。")
                    self.click_start_test(page)
                elif not self.is_completed(page):
                    self.click_start_test(page)

                # ------------------------------------------------
                # 开始答题
                # ------------------------------------------------

                question_number = 0
                empty_retry = 0
                failure_page_dumped = False

                while not self.stop_flag:

                    # ============================================
                    # 成功页：等待网站自己的 5 秒自动跳转
                    # ============================================

                    if self.is_completed(page):
                        if self.wait_success_auto_redirect(page):
                            question_number = 0
                            empty_retry = 0
                            failure_page_dumped = False
                            continue
                        break

                    # ============================================
                    # 失败页：导出诊断并选择下一个未完成课时
                    # ============================================

                    if self.is_failure_page(page):
                        if not failure_page_dumped:
                            failure_page_dumped = self.dump_failure_page(page)
                        if not self.click_next_uncompleted_course(page):
                            break
                        question_number = 0
                        empty_retry = 0
                        failure_page_dumped = False
                        self.click_start_test(page)
                        time.sleep(0.8)
                        continue

                    # ============================================
                    # 提取题目
                    # ============================================

                    question, options = (
                        self.extract_question(
                            page
                        )
                    )

                    # ============================================
                    # 再次检测完成
                    # ============================================

                    if self.is_completed(page):
                        if self.wait_success_auto_redirect(page):
                            question_number = 0
                            empty_retry = 0
                            failure_page_dumped = False
                            continue
                        break

                    # ============================================
                    # 没识别到题目
                    # ============================================

                    if not question:

                        empty_retry += 1

                        self.log.emit(
                            "⚠ 暂时没有识别到题目，"
                            f"等待页面加载…… "
                            f"({empty_retry}/5)"
                        )

                        if empty_retry >= 5:

                            self.log.emit(
                                "⚠ 连续 5 次没有识别到题目。"
                            )

                            self.log.emit(
                                "请检查足下页面是否正常显示。"
                            )

                            break

                        time.sleep(
                            1
                        )

                        continue

                    empty_retry = 0

                    question_number += 1

                    self.log.emit(
                        ""
                    )

                    self.log.emit(
                        f"第 {question_number} 题"
                    )

                    self.log.emit(
                        f"题目：{question}"
                    )

                    # ============================================
                    # 没识别到选项
                    # ============================================

                    if not options:

                        self.log.emit(
                            "⚠ 未识别到选项。"
                        )

                        time.sleep(
                            1
                        )

                        continue

                    # ============================================
                    # 显示选项
                    # ============================================

                    for letter in [
                        "A",
                        "B",
                        "C",
                        "D"
                    ]:

                        if letter in options:

                            self.log.emit(
                                f"{letter}. "
                                f"{options[letter]}"
                            )

                    # ============================================
                    # 查本地题库
                    # ============================================

                    local = self.bank.find(
                        question
                    )

                    answers = None

                    if local:

                        answers = local.get(
                            "answers",
                            []
                        )

                        self.log.emit(
                            "✓ 本地题库命中"
                        )

                        self.log.emit(
                            "本地答案："
                            + ", ".join(
                                answers
                            )
                        )

                    # ============================================
                    # 本地没有 → DeepSeek
                    # ============================================

                    else:

                        self.log.emit(
                            "本地题库未命中。"
                        )

                        self.log.emit(
                            "正在请求 DeepSeek……"
                        )

                        try:

                            answers = (
                                self.ask_deepseek(
                                    question,
                                    options
                                )
                            )

                            self.log.emit(
                                "DeepSeek 答案："
                                + ", ".join(
                                    answers
                                )
                            )

                            # 自动保存
                            self.bank.add(
                                question,
                                answers,
                                "DeepSeek"
                            )

                            self.log.emit(
                                "✓ 已自动记录到本地题库。"
                            )

                        except Exception as e:

                            self.log.emit(
                                "✗ DeepSeek 请求失败："
                                + str(e)
                            )

                            time.sleep(
                                2
                            )

                            continue

                    # ============================================
                    # 点击答案
                    # ============================================

                    clicked = (
                        self.click_answers(
                            page,
                            answers,
                            options
                        )
                    )

                    if clicked:

                        self.log.emit(
                            "✓ 已选择："
                            + ", ".join(
                                clicked
                            )
                        )

                    else:

                        self.log.emit(
                            "⚠ 没有成功点击答案。"
                        )

                        time.sleep(
                            1
                        )

                        continue

                    # ============================================
                    # 答题后等待
                    # ============================================

                    time.sleep(
                        self.delay
                    )

                    if self.stop_flag:

                        break

                    # ============================================
                    # 点击下一题
                    # ============================================

                    if self.is_completed(page):
                        if self.wait_success_auto_redirect(page):
                            question_number = 0
                            empty_retry = 0
                            failure_page_dumped = False
                            continue
                        break

                    next_clicked = (
                        self.click_next(
                            page
                        )
                    )

                    if next_clicked:

                        self.log.emit(
                            "→ 已点击“下一题”"
                        )

                    else:

                        # 有些最后一题会直接完成
                        time.sleep(
                            0.5
                        )

                        if self.is_completed(
                            page
                        ):

                            self.log.emit(
                                "🎉 测评完成！"
                            )

                            break

                        self.log.emit(
                            "⚠ 没找到“下一题”按钮。"
                        )

                    # ============================================
                    # 等待下一题加载
                    # ============================================

                    time.sleep(
                        max(
                            0.5,
                            self.delay
                        )
                    )

            except Exception as e:

                self.log.emit(
                    ""
                )

                self.log.emit(
                    "错误："
                    f"{type(e).__name__}: {e}"
                )

            finally:
                # connect_over_cdp 连接的是用户启动的 Edge。
                # 这里只结束 Playwright 连接，不主动关闭整个 Edge 浏览器。
                self.log.emit(
                    ""
                )

                self.log.emit(
                    "程序已结束。"
                )


# ============================================================
# 主窗口
# ============================================================

class MainWindow(QWidget):

    def __init__(self):

        super().__init__()

        self.worker = None

        self.setWindowTitle(
            "DeepSeek 足下自动测评助手"
        )

        self.resize(
            850,
            650
        )

        layout = QVBoxLayout()

        # ====================================================
        # API Key
        # ====================================================

        row1 = QHBoxLayout()

        row1.addWidget(
            QLabel(
                "DeepSeek API Key："
            )
        )

        self.api_key = QLineEdit()

        self.api_key.setEchoMode(
            QLineEdit.Password
        )

        row1.addWidget(
            self.api_key
        )

        layout.addLayout(
            row1
        )

        # ====================================================
        # 模型
        # ====================================================

        row2 = QHBoxLayout()

        row2.addWidget(
            QLabel(
                "模型："
            )
        )

        self.model = QLineEdit(
            "deepseek-flash"
        )

        row2.addWidget(
            self.model
        )

        layout.addLayout(
            row2
        )

        # ====================================================
        # Edge CDP
        # ====================================================

        row3 = QHBoxLayout()

        row3.addWidget(
            QLabel(
                "Edge CDP 端口："
            )
        )

        self.port = QLineEdit(
            "9222"
        )

        row3.addWidget(
            self.port
        )

        self.edge_button = QPushButton(
            "启动 Edge（9222）"
        )
        self.edge_button.clicked.connect(
            self.start_edge
        )
        row3.addWidget(
            self.edge_button
        )

        layout.addLayout(
            row3
        )

        # ====================================================
        # 延迟
        # ====================================================

        row4 = QHBoxLayout()

        row4.addWidget(
            QLabel(
                "每题延迟："
            )
        )

        self.delay = QLineEdit(
            "2"
        )

        row4.addWidget(
            self.delay
        )

        row4.addWidget(
            QLabel(
                "秒"
            )
        )

        layout.addLayout(
            row4
        )

        # ====================================================
        # 按钮
        # ====================================================

        button_layout = QHBoxLayout()

        self.start_button = QPushButton(
            "开始自动测评"
        )

        self.stop_button = QPushButton(
            "停止"
        )

        self.stop_button.setEnabled(
            False
        )

        button_layout.addWidget(
            self.start_button
        )

        button_layout.addWidget(
            self.stop_button
        )

        layout.addLayout(
            button_layout
        )

        # ====================================================
        # 日志
        # ====================================================

        layout.addWidget(
            QLabel(
                "运行日志："
            )
        )

        self.log_box = QTextEdit()

        self.log_box.setReadOnly(
            True
        )

        layout.addWidget(
            self.log_box
        )

        self.setLayout(
            layout
        )

        # ====================================================
        # 信号
        # ====================================================

        self.start_button.clicked.connect(
            self.start_worker
        )

        self.stop_button.clicked.connect(
            self.stop_worker
        )

    # ========================================================
    # 启动 Edge（CDP 9222）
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

    # ========================================================
    # 开始
    # ========================================================

    def start_worker(self):

        if (
            self.worker
            and
            self.worker.isRunning()
        ):

            return

        api_key = (
            self.api_key.text()
            .strip()
        )

        model = (
            self.model.text()
            .strip()
        )

        port = (
            self.port.text()
            .strip()
        )

        delay = (
            self.delay.text()
            .strip()
        )

        try:
            port_number = int(port or "9222")
            if not (1 <= port_number <= 65535):
                raise ValueError
        except ValueError:
            self.append_log("端口必须是 1-65535 之间的整数。")
            return

        self.log_box.clear()

        self.start_button.setEnabled(
            False
        )

        self.stop_button.setEnabled(
            True
        )

        self.worker = Worker(
            api_key,
            model,
            port,
            delay
        )

        self.worker.log.connect(
            self.append_log
        )

        self.worker.finished.connect(
            self.worker_finished
        )

        self.worker.start()

    # ========================================================
    # 停止
    # ========================================================

    def stop_worker(self):

        if self.worker:

            self.worker.stop()

    # ========================================================
    # 线程结束
    # ========================================================

    def worker_finished(self):

        self.start_button.setEnabled(
            True
        )

        self.stop_button.setEnabled(
            False
        )

        self.append_log(
            "================================"
        )

        self.append_log(
            "任务结束"
        )

        self.append_log(
            "================================"
        )

    # ========================================================
    # 日志
    # ========================================================

    def append_log(
        self,
        text
    ):

        self.log_box.append(
            text
        )


# ============================================================
# 程序入口
# ============================================================

def main():

    app = QApplication(
        sys.argv
    )

    window = MainWindow()

    window.show()

    sys.exit(
        app.exec()
    )


if __name__ == "__main__":

    main()