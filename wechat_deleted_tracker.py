#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""微信好友关系核查结果记录工具（纯本地，不连接、不操作微信客户端）

用法示例：
  python3 wechat_deleted_tracker.py parse              # 从剪贴板解析微信提示文本并标记
  python3 wechat_deleted_tracker.py parse --file t.txt # 从文件解析
  python3 wechat_deleted_tracker.py add 张三 李四       # 手动标记已删除
  python3 wechat_deleted_tracker.py mark 张三 friend    # 改状态：deleted/friend/unknown
  python3 wechat_deleted_tracker.py list                # 查看全部记录
  python3 wechat_deleted_tracker.py export              # 导出 CSV / Markdown
"""

import argparse
import csv
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

DATA_FILE = Path(__file__).with_name("wechat_check_records.json")
STATUS_LABEL = {"deleted": "已删除我", "friend": "仍是好友", "unknown": "不确定"}
REMARK_TAG = "【已删我】"

# 微信各类提示里常见的非人名词，用于过滤误识别
STOP_WORDS = {
    "群聊", "群", "好友", "朋友", "微信", "验证", "对方", "你", "我", "对方好友",
    "朋友验证", "聊天", "成员", "联系人", "邀请", "添加", "确认", "取消", "确定",
    "无法邀请", "无法添加", "不是好友", "不是你的好友", "不能添加",
    "无法将", "无法把", "不能将", "添加到群聊", "以下", "如下",
}

# 从提示语中抓名字：引号内 / 特定提示词之后
QUOTED_RE = re.compile(r"[「『《\"“']([^」』》\"”']{1,40})[」』》\"”']")
MARKER_RE = re.compile(
    r"(?:无法(?:将|邀请|添加|把)|不能(?:将|邀请|添加)|已删除|删除了你|"
    r"开启了朋友验证|需对方同意|不在你的好友列表|无法加入群聊|请重新邀请|"
    r"以下(?:好友|成员|联系人)?|如下(?:好友|成员|联系人)?)\s*[:：]?\s*([^\n。!！?？;；]+)"
)
# 专门处理「你不是X的好友」「X不是你的好友」句式（非贪婪，避免把「的」并入名字）
NOT_FRIEND_RE = re.compile(
    r"(?:你|对方)?不是([\u4e00-\u9fa5A-Za-z0-9_·\-]{1,30}?)(?:的)?好友"
    r"|([\u4e00-\u9fa5A-Za-z0-9_·\-]{1,30}?)不是(?:你的|我的|对方)?好友"
)
SPLIT_RE = re.compile(r"[、,，;；:：/|\s「」『』《》\"“'’]+")
BAD_NAME_RE = re.compile(r"[中国]?\s*(?:好友|群聊|朋友验证|微信|成员|联系人)")


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def load_records():
    if not DATA_FILE.exists():
        return {}
    try:
        with DATA_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError) as e:
        print(f"读取记录失败：{e}", file=sys.stderr)
        return {}


def save_records(records):
    with DATA_FILE.open("w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2, sort_keys=True)


def clean_name(name):
    """清洗单个候选人名，返回 None 表示不像人名"""
    name = name.strip().strip("，,。；;、：:！!？?~ -「」『』《》\"\"''“”")
    if not name or len(name) > 40:
        return None
    if name in STOP_WORDS or BAD_NAME_RE.search(name):
        return None
    if re.fullmatch(r"[\d\W_]+", name, re.UNICODE):
        return None
    return name


def extract_names(text, literal=False):
    """从微信提示文本中提取人名；literal=True 时把整段当作纯名单"""
    if literal:
        parts = SPLIT_RE.split(text)
    else:
        parts = []
        for m in QUOTED_RE.finditer(text):
            parts.append(m.group(1))
        for m in MARKER_RE.finditer(text):
            parts.append(m.group(1))
        for m in NOT_FRIEND_RE.finditer(text):
            parts.append(m.group(1) or m.group(2))
        if not parts:
            # 没有明显提示词时，退化为按行/分隔符当名单处理
            parts = SPLIT_RE.split(text)
        # 对长片段再按分隔符切一次
        expanded = []
        for p in parts:
            expanded.extend(SPLIT_RE.split(p))
        parts = expanded

    seen, result = set(), []
    for p in parts:
        name = clean_name(p)
        if name and name not in seen:
            seen.add(name)
            result.append(name)
    return result


def read_input(args):
    if args.file:
        return Path(args.file).read_text(encoding="utf-8")
    if args.text:
        return args.text
    if not sys.stdin.isatty():
        return sys.stdin.read()
    if sys.platform == "darwin":
        try:
            return subprocess.check_output(["pbpaste"], text=True)
        except (OSError, subprocess.CalledProcessError):
            pass
    print("无法读取剪贴板，请把微信提示文本粘贴到文件后用 --file 指定，或直接传 --text。", file=sys.stderr)
    return ""


def cmd_parse(args):
    text = read_input(args)
    if not text.strip():
        print("没有读到文本内容。")
        return
    names = extract_names(text, literal=args.literal)
    if not names:
        print("未识别出人名，可用 --literal 把输入当作纯名单处理。")
        return
    records = load_records()
    ts = now_str()
    added = 0
    for name in names:
        if name not in records or records[name]["status"] != "deleted":
            added += 1
        records[name] = {
            "status": "deleted",
            "updated": ts,
            "source": "parse",
            "note": args.note or "",
        }
    save_records(records)
    print(f"识别到 {len(names)} 人，标记「已删除我」{added} 人（累计 {len(records)} 条记录）：")
    for name in names:
        print(f"  - {name}")


def cmd_add(args):
    records = load_records()
    ts = now_str()
    for name in args.names:
        name = clean_name(name)
        if not name:
            continue
        records[name] = {
            "status": "deleted",
            "updated": ts,
            "source": "manual",
            "note": args.note or "",
        }
    save_records(records)
    print(f"已标记 {len(args.names)} 人，当前共 {len(records)} 条记录。")


def cmd_mark(args):
    if args.status not in STATUS_LABEL:
        print(f"状态须为：{', '.join(STATUS_LABEL)}", file=sys.stderr)
        return
    records = load_records()
    name = clean_name(args.name)
    if name not in records:
        print(f"记录中不存在：{name}（可先用 add 添加）")
        return
    records[name]["status"] = args.status
    records[name]["updated"] = now_str()
    save_records(records)
    print(f"{name} -> {STATUS_LABEL[args.status]}")


def cmd_remove(args):
    records = load_records()
    removed = 0
    for name in args.names:
        if name in records:
            del records[name]
            removed += 1
    save_records(records)
    print(f"已移除 {removed} 条记录。")


def cmd_list(args):
    records = load_records()
    if not records:
        print("暂无记录。")
        return
    order = {"deleted": 0, "unknown": 1, "friend": 2}
    items = sorted(records.items(), key=lambda kv: (order.get(kv[1]["status"], 9), kv[0]))
    for status in ("deleted", "unknown", "friend"):
        group = [(n, r) for n, r in items if r["status"] == status]
        if not group:
            continue
        print(f"\n【{STATUS_LABEL[status]}】{len(group)} 人")
        for name, r in group:
            note = f"  ({r['note']})" if r.get("note") else ""
            print(f"  - {name}  [{r['updated']}]{note}")


def cmd_export(args):
    records = load_records()
    if not records:
        print("暂无记录可导出。")
        return
    out_dir = Path(args.out).resolve() if args.out else Path(__file__).parent
    csv_path = out_dir / "wechat_deleted_result.csv"
    md_path = out_dir / "wechat_deleted_result.md"
    deleted = sorted(n for n, r in records.items() if r["status"] == "deleted")

    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["好友昵称", "核查结果", "建议备注", "更新时间", "备注"])
        for name, r in sorted(records.items()):
            w.writerow([
                name,
                STATUS_LABEL[r["status"]],
                (REMARK_TAG + name) if r["status"] == "deleted" else "",
                r["updated"],
                r.get("note", ""),
            ])

    with md_path.open("w", encoding="utf-8") as f:
        f.write(f"# 微信好友核查结果（{now_str()}）\n\n")
        f.write(f"已删除我：{len(deleted)} 人\n\n")
        for name in deleted:
            f.write(f"- {REMARK_TAG}{name}\n")
        f.write("\n## 全部记录\n\n")
        f.write("| 好友昵称 | 结果 | 更新时间 |\n| --- | --- | --- |\n")
        for name, r in sorted(records.items()):
            f.write(f"| {name} | {STATUS_LABEL[r['status']]} | {r['updated']} |\n")

    print(f"已导出：\n  {csv_path}\n  {md_path}")


def main():
    parser = argparse.ArgumentParser(description="微信好友核查结果本地记录工具（不操作微信客户端）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("parse", help="从剪贴板/文件/stdin 解析微信提示文本并标记已删除")
    p.add_argument("--file", help="提示文本文件路径")
    p.add_argument("--text", help="直接传入提示文本")
    p.add_argument("--literal", action="store_true", help="把输入当作纯名单（每行或用顿号/逗号分隔）")
    p.add_argument("--note", help="附加备注")
    p.set_defaults(func=cmd_parse)

    p = sub.add_parser("add", help="手动标记若干人为已删除")
    p.add_argument("names", nargs="+")
    p.add_argument("--note", help="附加备注")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("mark", help="修改某人的核查状态")
    p.add_argument("name")
    p.add_argument("status", choices=list(STATUS_LABEL))
    p.set_defaults(func=cmd_mark)

    p = sub.add_parser("remove", help="删除记录")
    p.add_argument("names", nargs="+")
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("list", help="查看全部记录")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("export", help="导出 CSV 和 Markdown")
    p.add_argument("--out", help="输出目录，默认为脚本所在目录")
    p.set_defaults(func=cmd_export)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
