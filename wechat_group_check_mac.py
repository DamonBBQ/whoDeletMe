#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""macOS 微信「发起群聊」半自动核查脚本（CoreGraphics 事件 + 截图 OCR）

只复现手动操作：点「+」→「发起群聊」→ 搜索并勾选联系人 →「完成」→ 读取无法入群提示。
不 Hook 微信、不破解协议、不读数据库、不向任何会话发送消息。

兼容微信 3.8.7 / 4.1.5：按钮位置通过 OCR 动态识别，窗口移动后按相对偏移自动同步。

风险提示：此类自动化违反微信个人账号使用规范，可能导致限制登录或封号，请自行决定是否使用。

使用步骤：
  1. 系统设置 → 隐私与安全性 → 屏幕录制，给运行本脚本的终端授权
  2. 打开微信 Mac 客户端，保持主窗口可见
  3. python3 wechat_group_check_mac.py check        # 检查截图/事件/OCR 能力
  4. python3 wechat_group_check_mac.py probe        # 截图识别并校准坐标
  5. python3 wechat_group_check_mac.py dry-run --names names.txt
  6. python3 wechat_group_check_mac.py run --names names.txt --confirm
  7. python3 wechat_deleted_tracker.py parse --file wechat_prompts.log
"""

import argparse
import json
import random
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
UI_SRC = BASE / "mac_ui.swift"
UI_BIN = BASE / ".mac_ui_bin"
CONFIG_FILE = BASE / "wechat_check_config.json"
PROMPT_LOG = BASE / "wechat_prompts.log"
ACTION_LOG = BASE / "wechat_group_check.log"
PROBE_FILE = BASE / "wechat_ax_probe.txt"
SCREEN_FILE = BASE / "wechat_screen.png"
TRACKER = BASE / "wechat_deleted_tracker.py"

POINTS = ["plus", "new_group", "search", "done", "dialog_ok", "cancel", "group_more"]
POINT_DESC = {
    "plus": "主界面搜索框右侧「+」新建按钮",
    "new_group": "弹出菜单中的「发起群聊」",
    "search": "选人弹窗顶部搜索框",
    "done": "选人弹窗「完成 / 发起群聊」确认按钮（OCR 优先）",
    "dialog_ok": "无法邀请提示弹窗的「确定」按钮（OCR 优先）",
    "cancel": "选人弹窗「取消」按钮（OCR 优先）",
    "group_more": "群聊界面右上角「…」按钮（用于自动退群）",
}

# 微信 4.1.5 实测偏移
# 主界面按钮相对主窗口左上角；选人弹窗是独立窗口，其控件相对弹窗左上角
WINDOW_OFFSETS = {
    "plus": [244, 33],
    "new_group": [247, 82],
    "group_more": [1063, 32],  # 群聊界面右上角「…」（相对主窗口左上角）
}
PICKER_OFFSETS = {
    "search": [165, 35],
    "done": [605, 494],
    "dialog_ok": [425, 494],
    "cancel": [425, 494],
}

DEFAULT_CONFIG = {
    "batch_size": 20,
    "ui_delay": 0.4,
    "search_delay": 0.8,
    "select_mode": "radio",  # radio / return
    "select_offset_x": -133,  # 搜索框中心 -> 第一个结果单选圆圈的水平偏移
    "select_offset_y": 85,    # 搜索框中心 -> 第一个结果单选圆圈的垂直偏移
    "new_group_double_click": False,  # 4.1.5 由 OCR 判断是否已展开菜单
    "batch_pause": 5.0,       # 批次之间随机等待，降低风控概率
    "max_per_run": 100,       # 单次运行最多处理人数
    "auto_leave": True,       # 每批建群后自动「退出群聊 + 清空聊天记录」，不发消息
    "window_offsets": WINDOW_OFFSETS,
    "picker_offsets": PICKER_OFFSETS,
    "points": {
        "plus": [1523 + 244, 386 + 33],
        "new_group": [1523 + 247, 386 + 82],
        "group_more": [1523 + 1063, 386 + 32],
        "search": [1483 + 165, 558 + 35],
        "done": [1483 + 605, 558 + 494],
        "dialog_ok": [1483 + 425, 558 + 494],
        "cancel": [1483 + 425, 558 + 494],
    },
}

PROMPT_KEYWORDS = ("无法", "不是", "好友", "邀请", "验证", "确定", "我知道了", "取消", "已选择", "完成")
RISK_KEYWORDS = ("操作频繁", "请稍后", "过于频繁", "限制", "异常", "风险")
DIALOG_OK_KEYWORDS = ("确定", "我知道了", "好的", "知道了")


def log(msg):
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line)
    with ACTION_LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_config():
    if CONFIG_FILE.exists():
        cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        merged = dict(DEFAULT_CONFIG)
        merged.update(cfg)
        merged["points"] = {**DEFAULT_CONFIG["points"], **cfg.get("points", {})}
        merged["window_offsets"] = {**DEFAULT_CONFIG["window_offsets"], **cfg.get("window_offsets", {})}
        merged["picker_offsets"] = {**DEFAULT_CONFIG["picker_offsets"], **cfg.get("picker_offsets", {})}
        return merged
    return json.loads(json.dumps(DEFAULT_CONFIG))


def save_config(cfg):
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def ensure_ui_bin():
    if not UI_SRC.exists():
        raise RuntimeError(f"缺少辅助工具 {UI_SRC}")
    if not UI_BIN.exists() or UI_BIN.stat().st_mtime < UI_SRC.stat().st_mtime:
        r = subprocess.run(["swiftc", "-O", str(UI_SRC), "-o", str(UI_BIN)], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("编译 mac_ui.swift 失败：" + r.stderr.strip())
    return str(UI_BIN)


def ui(*args):
    r = subprocess.run([ensure_ui_bin(), *[str(a) for a in args]], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or f"UI 操作失败：{args}")
    return r.stdout.strip()


def capture(path=SCREEN_FILE):
    r = subprocess.run(["screencapture", "-x", str(path)], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("截屏失败：" + (r.stderr.strip() or "请检查「屏幕录制」权限"))
    return Path(path)


def ocr(path=SCREEN_FILE):
    """返回 [(文本, x, y, w, h), ...]，坐标为屏幕逻辑点"""
    result = []
    for line in ui("ocr", str(path)).splitlines():
        text, sep, coord = line.rpartition(" | ")
        if not sep:
            continue
        try:
            x, y, w, h = [int(v.strip()) for v in coord.split(",")]
            result.append((text.strip(), x, y, w, h))
        except ValueError:
            continue
    return result


def ocr_find(items, keywords, exclude=(), region=None, exact=False):
    """按关键词找文字中心坐标，返回 (文本, cx, cy)

    region=(x1, y1, x2, y2) 限定搜索区域，避免命中其他窗口的同名文字。
    """
    for text, x, y, w, h in items:
        t = text.strip()
        cx, cy = x + w / 2, y + h / 2
        if region and not (region[0] <= cx <= region[2] and region[1] <= cy <= region[3]):
            continue
        matched = (t in keywords) if exact else any(k in t for k in keywords)
        if matched and not any(e in t for e in exclude):
            return t, cx, cy
    return None


def picker_window():
    """获取「发起群聊」选人弹窗窗口 (x, y, w, h)"""
    for line in ui("windows").splitlines():
        parts = [s.strip() for s in line.split("|")]
        if len(parts) >= 3 and parts[0] in ("微信", "WeChat") and "发起群聊" in parts[2]:
            try:
                x, y, w, h = [int(v) for v in parts[1].split(",")]
                return x, y, w, h
            except ValueError:
                continue
    return None


def window_region():
    """当前有效交互区域：弹窗打开时取弹窗，否则取微信主窗口"""
    win = picker_window() or wechat_window()
    if not win:
        return None
    x, y, w, h = win
    return x, y, x + w, y + h


def check_permission():
    try:
        ensure_ui_bin()
        p = capture()
        lines = ocr(p)
        w = ui("mouse", 1, 1)
        print(f"能力检查通过：截屏正常、OCR 识别 {len(lines)} 行、鼠标事件可用（{w}）")
        print(f"当前截图：{p}")
        return True
    except RuntimeError as e:
        print("能力检查失败：" + str(e))
        print("请到 系统设置 → 隐私与安全性 → 屏幕录制，给运行本脚本的终端授权。")
        return False


def wechat_window():
    """通过 CoreGraphics 窗口列表获取微信主窗口 (x, y, w, h)"""
    candidates = []
    for line in ui("windows").splitlines():
        parts = [s.strip() for s in line.split("|")]
        if len(parts) >= 3 and parts[0] in ("微信", "WeChat"):
            try:
                x, y, w, h = [int(v) for v in parts[1].split(",")]
                if w > 600 and h > 400 and parts[2] == "微信":
                    candidates.append((x, y, w, h))
            except ValueError:
                continue
    return candidates[0] if candidates else None


def sync_points(cfg):
    win = wechat_window()
    if not win:
        print("未找到可见的微信主窗口，请先把微信窗口显示出来。")
        return cfg
    x, y, w, h = win
    if x < 0 or y < 0 or x + w > 2560 or y + h > 1440:
        print(f"警告：微信窗口 {win} 部分超出屏幕，请把窗口完整移到屏幕内再执行。")
    for k, v in (cfg.get("window_offsets") or WINDOW_OFFSETS).items():
        cfg["points"][k] = [int(x + v[0]), int(y + v[1])]
    picker = picker_window()
    if picker:
        px, py, _, _ = picker
        for k, v in (cfg.get("picker_offsets") or PICKER_OFFSETS).items():
            cfg["points"][k] = [int(px + v[0]), int(py + v[1])]
    return cfg


def activate_wechat():
    r = subprocess.run(["open", "-a", "WeChat"], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("无法唤起微信：" + r.stderr.strip())
    time.sleep(0.5)


def click_point(x, y):
    ui("click", int(x), int(y))


def keystroke(text):
    ui("type", text)


def select_all():
    ui("cmdkey", 0)


def key_code(code):
    ui("key", int(code))


def probe():
    cfg = sync_points(load_config())
    win = wechat_window()
    print("微信窗口：" + (str(win) if win else "未找到"))
    p = capture()
    lines = ocr(p)
    clean = [(t, f"{x},{y},{w},{h}") for t, x, y, w, h in lines]
    PROBE_FILE.write_text("\n".join(f"{t} | {c}" for t, c in clean) + "\n", encoding="utf-8")
    print(f"已截图并识别 {len(lines)} 行文字，保存到 {PROBE_FILE}")
    print("关键控件识别结果：")
    for t, c in clean:
        if any(k in t for k in ("搜索", "发起群聊", "取消", "确定", "完成", "无法", "不是好友", "邀请")):
            print(f"  {t} | {c}")
    print("\n当前绝对坐标（已按窗口位置同步）：")
    for k in POINTS:
        print(f"  {k:10s} {cfg['points'].get(k)}  # {POINT_DESC[k]}")
    save_config(cfg)


def check_ready(cfg):
    missing = [k for k in ("plus", "new_group", "search") if cfg["points"].get(k) is None]
    if missing:
        print("以下控件尚未标定坐标：", ", ".join(missing))
        for k in missing:
            print(f"  point {k} X Y   # {POINT_DESC[k]}")
        return False
    return True


def load_names(path):
    text = Path(path).read_text(encoding="utf-8")
    names, seen = [], set()
    for line in text.splitlines():
        n = line.strip().strip("，,、;；")
        if n and n not in seen and not n.startswith("#"):
            seen.add(n)
            names.append(n)
    return names


def open_picker(cfg):
    """打开「发起群聊」选人弹窗；用 OCR 判断菜单是否已展开"""
    pts = cfg["points"]
    d = cfg["ui_delay"]
    click_point(*pts["plus"])
    time.sleep(d)
    click_point(*pts["new_group"])
    time.sleep(0.3)
    items = ocr(capture())
    if not ocr_find(items, ("发起群聊", "添加朋友", "新建笔记"), region=window_region(), exact=True):
        click_point(*pts["new_group"])
    time.sleep(d + 0.4)
    sync_points(cfg)


def select_contact(name, cfg, dry=False):
    pts = cfg["points"]
    d = cfg["ui_delay"]
    sx, sy = pts["search"]
    if dry:
        log(f"    [模拟] 搜索并勾选：{name}")
        return True
    # 剪贴板粘贴比合成 Unicode 按键更可靠（尤其中文昵称）
    subprocess.run(["pbcopy"], input=name, text=True, check=True)
    click_point(sx, sy)
    time.sleep(0.15)
    select_all()
    time.sleep(0.1)
    ui("cmdkey", 9)  # Cmd+V
    time.sleep(cfg["search_delay"])

    items = ocr(capture())
    # 校验搜索结果是否包含目标昵称（必须位于搜索框下方，避免把搜索框自身文字当成结果）
    reg = window_region()
    if reg:
        reg = (reg[0], sy + 55, reg[2], reg[3])
    hit = ocr_find(items, (name,), exclude=("搜索", "已选择", "完成", "取消", "发起群聊"),
                   region=reg)
    if not hit:
        log(f"    [跳过] 未搜到「{name}」或 OCR 未识别，请人工核对")
        return False
    if cfg["select_mode"] == "radio":
        click_point(sx + cfg["select_offset_x"], sy + cfg["select_offset_y"])
    else:
        key_code(36)
    time.sleep(d)
    return True


def resolve_button(cfg, key, keywords, exclude=(), exact=True):
    """优先在微信窗口内用 OCR 精确找按钮中心；找不到则回退到配置坐标"""
    items = ocr(capture())
    hit = ocr_find(items, keywords, exclude=exclude, region=window_region(), exact=exact)
    if hit:
        _, cx, cy = hit
        return (int(cx), int(cy)), True
    return cfg["points"].get(key), False


def leave_group(cfg):
    """建群成功后自动「退出群聊 + 清空聊天记录」，全程不发任何消息。

    微信 4.1.5 实测流程：右上角「…」→ 详情面板滚到底 →「退出群聊」
    → 勾选「清空聊天记录」→ 红色「确定」→ 如会话残留再点一次「清空聊天记录」。
    Vision 无法识别红色「确定」，以同弹窗内「取消」为锚点右移 121px。
    """
    d = cfg["ui_delay"]
    win = wechat_window()
    if not win:
        log("  [退群] 未找到微信主窗口，跳过自动退群。")
        return False
    wx, wy, ww, wh = win
    region = (wx, wy, wx + ww, wy + wh)
    right_panel = (wx + int(ww * 0.6), wy, wx + ww, wy + wh)

    items = ocr(capture())
    if not ocr_find(items, ("加入群聊", "邀请你加入"), region=region):
        log("  [退群] 未检测到新建群聊界面，跳过自动退群。")
        return False

    try:
        click_point(*cfg["points"]["group_more"])
        time.sleep(d + 0.4)
        items = ocr(capture())
        if not ocr_find(items, ("群聊名称", "查找聊天内容"), region=right_panel, exact=True):
            log("  [退群] 群聊详情未打开，跳过自动退群，请手动处理。")
            return False

        # 在右侧详情面板向下滚动，直到出现「退出群聊 / 删除并退出」
        sx, sy = wx + int(ww * 0.84), wy + int(wh * 0.55)
        leave = None
        for _ in range(6):
            items = ocr(capture())
            leave = ocr_find(items, ("退出群聊", "删除并退出"), region=right_panel, exact=True)
            if leave:
                break
            ui("scroll", sx, sy, -400)
            time.sleep(0.35)
        if not leave:
            log("  [退群] 未找到「退出群聊」按钮，请手动退出该群。")
            return False

        log(f"  [退群] 点击「{leave[0]}」({int(leave[1])}, {int(leave[2])})")
        click_point(int(leave[1]), int(leave[2]))
        time.sleep(d + 0.4)

        items = ocr(capture())
        cancel = ocr_find(items, ("取消",), region=region, exact=True)
        if not cancel:
            log("  [退群] 未找到确认弹窗，请手动确认退出。")
            return False
        cx, cy = cancel[1], cancel[2]
        clear_opt = next(
            (it for it in items if it[0].strip() == "清空聊天记录" and abs(it[2] - cy) < 100),
            None,
        )
        if clear_opt:
            click_point(int(cx + 15), int(cy - 49))  # 勾选「清空聊天记录」
            time.sleep(0.15)
        click_point(int(cx + 121), int(cy))          # 红色「确定」
        time.sleep(d + 0.6)

        # 退群后详情面板底部通常变为「删除聊天」（部分版本为「清空聊天记录」），点一次清掉会话
        items = ocr(capture())
        clear = ocr_find(items, ("删除聊天", "清空聊天记录"), region=right_panel, exact=True)
        if clear:
            click_point(int(clear[1]), int(clear[2]))
            time.sleep(0.35)
            items = ocr(capture())
            ok = ocr_find(items, ("确定",), region=region, exact=True)
            if ok:
                click_point(int(ok[1]), int(ok[2]))
                time.sleep(0.35)
        key_code(53)  # Esc 收起群聊详情面板，避免影响下一批
        log("  [退群] 已自动退出群聊并删除本地会话（未发送任何消息）。")
        return True
    except Exception as e:
        log(f"  [退群] 自动退群失败：{e}，请手动删除刚建的群。")
        return False


def run_batch(names, cfg, dry=False, auto_mark=False, auto_leave=True):
    pts = cfg["points"]
    d = cfg["ui_delay"]
    log(f"开始一批，共 {len(names)} 人：" + "、".join(names))
    if dry:
        log("  [模拟] 点击「+」→「发起群聊」")
        for n in names:
            select_contact(n, cfg, dry=True)
        log("  [模拟] OCR 定位「完成」按钮，读取提示，OCR 定位「确定」按钮")
        log("  [模拟] 自动退出群聊并清空聊天记录（不要发消息）")
        return

    activate_wechat()
    open_picker(cfg)
    selected = []
    for n in names:
        if select_contact(n, cfg):
            selected.append(n)
    if not selected:
        log("  本批无人被勾选，取消弹窗。")
        cancel, _ = resolve_button(cfg, "cancel", ("取消",))
        if cancel:
            click_point(*cancel)
        return

    # 4.1.5 按钮为「完成」；3.8.7 为右上角「发起群聊」，按优先级匹配，避免命中弹窗标题
    done, from_ocr = resolve_button(cfg, "done", ("完成",), exclude=("已选择",))
    if not from_ocr:
        done, from_ocr = resolve_button(cfg, "done", ("发起群聊",), exclude=("已选择",))
    log(f"  点击确认按钮 {done}（{'OCR 识别' if from_ocr else '配置回退'}）")
    click_point(*done)
    time.sleep(d + 0.8)

    p = capture()
    items = ocr(p)
    region = window_region()
    prompt_lines = [
        t for t, x, y, w, h in items
        if (not region or region[0] <= x + w / 2 <= region[2] and region[1] <= y + h / 2 <= region[3])
        and any(k in t for k in PROMPT_KEYWORDS)
    ]
    batch_text = "\n".join(prompt_lines)
    with PROMPT_LOG.open("a", encoding="utf-8") as f:
        f.write(f"\n=== {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} 批次 ===\n")
        f.write(batch_text + "\n")
    log("本批界面提示：" + ("；".join(prompt_lines) if prompt_lines else "无（可能全部邀请成功）"))

    if any(k in batch_text for k in RISK_KEYWORDS):
        log("!! 检测到微信风控提示，已立即停止后续批次，请稍后再试。")
        sys.exit(2)

    # 只有真正出现提示弹窗时才点「确定」，避免误点进聊天窗口
    ok_btn = ocr_find(items, DIALOG_OK_KEYWORDS, region=window_region(), exact=True)
    if ok_btn:
        click_point(int(ok_btn[1]), int(ok_btn[2]))
        time.sleep(d)
    else:
        log("  未发现提示弹窗，跳过点击确定。")

    if auto_mark and TRACKER.exists() and batch_text.strip():
        subprocess.run([sys.executable, str(TRACKER), "parse", "--text", batch_text], check=False)

    if auto_leave and cfg.get("auto_leave", True):
        if not leave_group(cfg):
            input(">> 自动退群未完成，请手动「退出群聊」（切勿发消息），完成后按回车继续... ")
    else:
        input(">> 请在微信里手动「删除并退出」刚建的群（切勿发消息），完成后按回车继续下一批... ")


def main():
    p = argparse.ArgumentParser(description="macOS 微信发起群聊半自动核查（不发消息）")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="检查截屏、OCR 与鼠标事件能力")
    sub.add_parser("probe", help="截图识别当前界面并同步坐标")
    p_point = sub.add_parser("point", help="标定一个控件坐标")
    p_point.add_argument("name", choices=POINTS)
    p_point.add_argument("x", type=int)
    p_point.add_argument("y", type=int)

    p_show = sub.add_parser("config", help="查看/修改配置")
    p_show.add_argument("--batch-size", type=int)
    p_show.add_argument("--select-mode", choices=["radio", "return"])
    p_show.add_argument("--ui-delay", type=float)
    p_show.add_argument("--search-delay", type=float)
    p_show.add_argument("--batch-pause", type=float)
    p_show.add_argument("--max-per-run", type=int)

    for cmd in ("dry-run", "run"):
        q = sub.add_parser(cmd, help="预览或执行批量核查")
        q.add_argument("--names", required=True, help="待查昵称文件，每行一个")
        q.add_argument("--confirm", action="store_true", help="执行时必须显式确认已知封号风险")
        q.add_argument("--auto-mark", action="store_true", help="自动把本批识别文本交给 tracker 标记")
        q.add_argument("--no-leave", action="store_true", help="关闭自动退群，改为每批手动退出")
        q.add_argument("--no-pause", action="store_true", help="取消批次间随机等待（仅测试用）")

    args = p.parse_args()
    cfg = load_config()

    if args.cmd == "check":
        sys.exit(0 if check_permission() else 1)
    elif args.cmd == "probe":
        probe()
    elif args.cmd == "point":
        cfg["points"][args.name] = [args.x, args.y]
        win = wechat_window()
        if win:
            x, y, w, h = win
            if args.name in WINDOW_OFFSETS:
                cfg.setdefault("window_offsets", dict(WINDOW_OFFSETS))
                cfg["window_offsets"][args.name] = [args.x - x, args.y - y]
            else:
                px, py = (picker_window() or (x, y))[:2]
                cfg.setdefault("picker_offsets", dict(PICKER_OFFSETS))
                cfg["picker_offsets"][args.name] = [args.x - px, args.y - py]
        save_config(cfg)
        print(f"已设置 {args.name} = ({args.x}, {args.y})  [{POINT_DESC[args.name]}]")
    elif args.cmd == "config":
        for key in ("batch_size", "ui_delay", "search_delay", "batch_pause", "max_per_run"):
            val = getattr(args, key)
            if val is not None:
                cfg[key] = val
        cfg["batch_size"] = max(1, min(30, cfg["batch_size"]))
        cfg["ui_delay"] = max(0.1, cfg["ui_delay"])
        cfg["search_delay"] = max(0.2, cfg["search_delay"])
        cfg["batch_pause"] = max(0.0, cfg["batch_pause"])
        cfg["max_per_run"] = max(1, cfg["max_per_run"])
        if args.select_mode:
            cfg["select_mode"] = args.select_mode
        save_config(cfg)
        print(json.dumps(cfg, ensure_ascii=False, indent=2))
    else:
        cfg = sync_points(cfg)
        save_config(cfg)
        if not check_ready(cfg):
            sys.exit(1)
        names = load_names(args.names)
        if not names:
            print("名单为空。")
            sys.exit(1)
        names = names[:cfg["max_per_run"]]
        batch_size = min(cfg["batch_size"], 30)
        batches = [names[i:i + batch_size] for i in range(0, len(names), batch_size)]
        print(f"共 {len(names)} 人，每批 {batch_size} 人，分 {len(batches)} 批。")
        if args.cmd == "run" and not args.confirm:
            print("执行需加 --confirm，表示你已知悉违反微信使用规范及潜在封号风险。")
            sys.exit(1)
        if args.cmd == "run":
            print("自动化过程中不要动鼠标键盘；脚本不会发送任何消息。")
        dry = args.cmd == "dry-run"
        for idx, batch in enumerate(batches):
            run_batch(batch, cfg, dry=dry, auto_mark=args.auto_mark,
                      auto_leave=not args.no_leave)
            if not dry and idx < len(batches) - 1 and cfg["batch_pause"] > 0 and not args.no_pause:
                pause = cfg["batch_pause"] + random.uniform(0, 2)
                log(f"批次间等待 {pause:.1f} 秒以降低风控概率...")
                time.sleep(pause)
        log("全部批次完成。")


if __name__ == "__main__":
    main()
