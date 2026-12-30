#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""macOS 微信「发起群聊」半自动核查脚本（CoreGraphics 事件 + 截图 OCR）

只复现手动操作：点「+」→「发起群聊」→ 搜索并勾选联系人 →「发起群聊」→ 读取无法入群提示。
不 Hook 微信、不破解协议、不读数据库、不向任何会话发送消息。

风险提示：此类自动化违反微信个人账号使用规范，可能导致限制登录或封号，请自行决定是否使用。

使用步骤：
  1. 系统设置 → 隐私与安全性 → 屏幕录制，给运行本脚本的终端授权
  2. 打开微信 Mac 客户端，保持主窗口可见
  3. python3 wechat_group_check_mac.py check        # 检查截图/事件/OCR 能力
  4. python3 wechat_group_check_mac.py probe        # 截图识别并核对当前坐标
  5. python3 wechat_group_check_mac.py dry-run --names names.txt
  6. python3 wechat_group_check_mac.py run --names names.txt --confirm
  7. python3 wechat_deleted_tracker.py parse --file wechat_prompts.log
"""

import argparse
import json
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

POINTS = ["plus", "new_group", "search", "done", "dialog_ok", "cancel"]
POINT_DESC = {
    "plus": "主界面搜索框右侧「+」新建按钮",
    "new_group": "弹出菜单中的「发起群聊」",
    "search": "选人弹窗顶部搜索框",
    "done": "选人弹窗右上角「发起群聊」确认按钮",
    "dialog_ok": "无法邀请提示弹窗的「确定 / 我知道了」按钮",
    "cancel": "选人弹窗右下角「取消」按钮",
}

# 2026-12-30 在 MacWechat 3.8.7（窗口 1032x841）上实测通过
# 相对微信主窗口左上角的偏移，窗口移动后 probe 会自动重算绝对坐标
WINDOW_OFFSETS = {
    "plus": [244, 33],
    "new_group": [247, 82],
    "search": [327, 184],
    "done": [557, 184],
    "dialog_ok": [587, 645],
    "cancel": [587, 645],
}

DEFAULT_CONFIG = {
    "batch_size": 20,
    "ui_delay": 0.4,
    "search_delay": 0.7,
    "select_mode": "radio",  # radio / return
    "select_offset_x": -129,  # 搜索框中心 -> 第一个结果单选圆圈的水平偏移
    "select_offset_y": 84,    # 搜索框中心 -> 第一个结果单选圆圈的垂直偏移
    "new_group_double_click": True,
    "window_offsets": WINDOW_OFFSETS,
    "points": {k: [1263 + v[0], 453 + v[1]] for k, v in WINDOW_OFFSETS.items()},
}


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
    return ui("ocr", str(path)).splitlines()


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
    for line in ui("windows").splitlines():
        parts = [s.strip() for s in line.split("|")]
        if len(parts) >= 3 and parts[0] in ("微信", "WeChat"):
            try:
                x, y, w, h = [int(v) for v in parts[1].split(",")]
                if w > 400 and h > 300:
                    return x, y, w, h
            except ValueError:
                continue
    return None


def sync_points(cfg):
    """按当前微信窗口位置重算绝对坐标"""
    win = wechat_window()
    if not win:
        print("未找到可见的微信主窗口，请先把微信窗口显示出来。")
        return cfg
    x, y, w, h = win
    offsets = cfg.get("window_offsets") or WINDOW_OFFSETS
    cfg["points"] = {k: [x + v[0], y + v[1]] for k, v in offsets.items()}
    return cfg


def activate_wechat():
    r = subprocess.run(["open", "-a", "WeChat"], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("无法唤起微信：" + r.stderr.strip())
    time.sleep(0.6)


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
    save_config(cfg)
    win = wechat_window()
    print("微信窗口：" + (str(win) if win else "未找到"))
    p = capture()
    lines = ocr(p)
    PROBE_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"已截图并识别 {len(lines)} 行文字，保存到 {PROBE_FILE}")
    print("关键控件识别结果（坐标为屏幕像素/逻辑点 1:1）：")
    for line in lines:
        if any(k in line for k in ("搜索", "发起群聊", "取消", "确定", "无法", "不是好友", "邀请")):
            print("  " + line)
    print("\n当前绝对坐标（已按窗口位置同步）：")
    for k in POINTS:
        print(f"  {k:10s} {cfg['points'].get(k)}  # {POINT_DESC[k]}")


def check_ready(cfg):
    missing = [k for k in POINTS if cfg["points"].get(k) is None]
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


def select_contact(name, cfg, dry=False):
    pts = cfg["points"]
    d = cfg["ui_delay"]
    sx, sy = pts["search"]
    if dry:
        log(f"    [模拟] 搜索并勾选：{name}")
        return
    click_point(sx, sy)
    time.sleep(0.15)
    select_all()
    time.sleep(0.1)
    keystroke(name)
    time.sleep(cfg["search_delay"])
    if cfg["select_mode"] == "radio":
        click_point(sx + cfg["select_offset_x"], sy + cfg["select_offset_y"])
    else:
        key_code(36)
    time.sleep(d)


def run_batch(names, cfg, dry=False, auto_mark=False):
    pts = cfg["points"]
    d = cfg["ui_delay"]
    log(f"开始一批，共 {len(names)} 人：" + "、".join(names))
    if dry:
        log("  [模拟] 点击「+」→「发起群聊」")
        for n in names:
            select_contact(n, cfg, dry=True)
        log(f"  [模拟] 点击「发起群聊」({pts['done']})，截图 OCR 读取提示，点击「确定」({pts['dialog_ok']})")
        log("  [模拟] 请手动删除并退出群聊（不要发消息）")
        return

    activate_wechat()
    click_point(*pts["plus"])
    time.sleep(d)
    click_point(*pts["new_group"])
    if cfg.get("new_group_double_click"):
        time.sleep(0.3)
        click_point(*pts["new_group"])
    time.sleep(d + 0.4)

    for n in names:
        select_contact(n, cfg, dry=False)

    click_point(*pts["done"])
    time.sleep(d + 0.8)

    p = capture()
    lines = ocr(p)
    texts = "\n".join(lines)
    with PROMPT_LOG.open("a", encoding="utf-8") as f:
        f.write(f"\n=== {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} 批次 ===\n")
        f.write(texts + "\n")
    log("已通过 OCR 读取本批界面文字，写入 " + str(PROMPT_LOG))
    for line in lines:
        if any(k in line for k in ("无法", "不是", "好友", "群聊", "邀请", "验证")):
            log("  提示：" + line.strip())

    click_point(*pts["dialog_ok"])
    time.sleep(d)
    if auto_mark and TRACKER.exists():
        subprocess.run([sys.executable, str(TRACKER), "parse", "--file", str(PROMPT_LOG)], check=False)

    input(">> 请在微信里手动「删除并退出」刚建的群（切勿发消息），完成后按回车继续下一批... ")


def main():
    p = argparse.ArgumentParser(description="macOS 微信发起群聊半自动核查（不发消息）")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="检查截屏、OCR 与鼠标事件能力")
    sub.add_parser("probe", help="截图识别当前界面并核对坐标")
    p_point = sub.add_parser("point", help="标定一个控件坐标")
    p_point.add_argument("name", choices=POINTS)
    p_point.add_argument("x", type=int)
    p_point.add_argument("y", type=int)

    p_show = sub.add_parser("config", help="查看/修改配置")
    p_show.add_argument("--batch-size", type=int)
    p_show.add_argument("--select-mode", choices=["radio", "return"])
    p_show.add_argument("--ui-delay", type=float)

    for cmd in ("dry-run", "run"):
        q = sub.add_parser(cmd, help="预览或执行批量核查")
        q.add_argument("--names", required=True, help="待查昵称文件，每行一个")
        q.add_argument("--confirm", action="store_true", help="执行时必须显式确认已知封号风险")
        q.add_argument("--auto-mark", action="store_true", help="自动把识别文本交给 tracker 标记")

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
            cfg.setdefault("window_offsets", dict(WINDOW_OFFSETS))
            cfg["window_offsets"][args.name] = [args.x - win[0], args.y - win[1]]
        save_config(cfg)
        print(f"已设置 {args.name} = ({args.x}, {args.y})  [{POINT_DESC[args.name]}]")
    elif args.cmd == "config":
        if args.batch_size is not None:
            cfg["batch_size"] = max(1, min(30, args.batch_size))
        if args.select_mode:
            cfg["select_mode"] = args.select_mode
        if args.ui_delay is not None:
            cfg["ui_delay"] = max(0.1, args.ui_delay)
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
        batch_size = min(cfg["batch_size"], 30)
        print(f"共 {len(names)} 人，每批 {batch_size} 人，分 {(len(names) + batch_size - 1) // batch_size} 批。")
        if args.cmd == "run" and not args.confirm:
            print("执行需加 --confirm，表示你已知悉违反微信使用规范及潜在封号风险。")
            sys.exit(1)
        if args.cmd == "run":
            print("自动化过程中不要动鼠标键盘；脚本不会发送任何消息。")
        dry = args.cmd == "dry-run"
        for i in range(0, len(names), batch_size):
            run_batch(names[i:i + batch_size], cfg, dry=dry, auto_mark=args.auto_mark)
        log("全部批次完成。")


if __name__ == "__main__":
    main()
