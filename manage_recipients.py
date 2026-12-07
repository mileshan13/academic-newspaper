# -*- coding: utf-8 -*-
"""学术快报 · 订阅邮箱管理工具
用法：
  python manage_recipients.py list
  python manage_recipients.py add alice@qq.com bob@163.com --name 同学
  python manage_recipients.py remove alice@qq.com
  python manage_recipients.py enable alice@qq.com
  python manage_recipients.py disable alice@qq.com
支持交互式直接回车输入邮箱：不带参数运行 `python manage_recipients.py` 即可。
"""
import argparse
import datetime
import json
import os
import re
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
RECIPIENTS_PATH = os.path.join(BASE, "recipients.json")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def load_data():
    if not os.path.exists(RECIPIENTS_PATH):
        return {"delivery_mode": "individual", "recipients": []}
    with open(RECIPIENTS_PATH, encoding="utf-8") as fh:
        data = json.load(fh)
    data.setdefault("delivery_mode", "individual")
    data.setdefault("recipients", [])
    return data


def save_data(data):
    with open(RECIPIENTS_PATH, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def normalize_emails(raw_list):
    out = []
    for item in raw_list:
        for part in re.split(r"[,;\s]+", item.strip()):
            if part:
                out.append(part)
    return out


def cmd_list(data):
    recs = data["recipients"]
    enabled_n = sum(1 for r in recs if r.get("enabled", True))
    print(f"订阅名单：{RECIPIENTS_PATH}（共 {len(recs)} 人，启用 {enabled_n} 人，模式：{data.get('delivery_mode', 'individual')}）")
    for idx, r in enumerate(recs, 1):
        flag = "ON " if r.get("enabled", True) else "OFF"
        name = f" ({r['name']})" if r.get("name") else ""
        added = f" [加入:{r['added']}]" if r.get("added") else ""
        print(f"  {idx}. [{flag}] {r['email']}{name}{added}")


def cmd_add(data, emails, name=""):
    existing = {r["email"].lower(): r for r in data["recipients"]}
    today = datetime.date.today().isoformat()
    added = []
    skipped = []
    invalid = []
    for em in normalize_emails(emails):
        if not EMAIL_RE.match(em):
            invalid.append(em)
            continue
        key = em.lower()
        if key in existing:
            if not existing[key].get("enabled", True):
                existing[key]["enabled"] = True
                added.append(f"{em} (已重新启用)")
            else:
                skipped.append(em)
        else:
            entry = {"email": em, "name": name, "enabled": True, "added": today}
            data["recipients"].append(entry)
            existing[key] = entry
            added.append(em)
    save_data(data)
    if added:
        print("已添加：", ", ".join(added))
    if skipped:
        print("已存在（跳过）：", ", ".join(skipped))
    if invalid:
        print("格式无效（未添加）：", ", ".join(invalid), file=sys.stderr)
        return 1
    return 0


def cmd_remove(data, emails):
    targets = {e.lower() for e in normalize_emails(emails)}
    before = len(data["recipients"])
    data["recipients"] = [r for r in data["recipients"] if r["email"].lower() not in targets]
    removed = before - len(data["recipients"])
    save_data(data)
    print(f"已移除 {removed} 个邮箱。")
    return 0


def cmd_toggle(data, emails, state):
    targets = {e.lower() for e in normalize_emails(emails)}
    changed = 0
    for r in data["recipients"]:
        if r["email"].lower() in targets:
            r["enabled"] = state
            changed += 1
    save_data(data)
    print(f"已{'启用' if state else '暂停'} {changed} 个邮箱。")
    return 0


def main():
    if len(sys.argv) == 1:
        data = load_data()
        cmd_list(data)
        print("\n直接输入要添加的邮箱（多个用空格或逗号隔开，直接回车退出）：")
        line = input("> ").strip()
        if line:
            rc = cmd_add(data, [line])
            cmd_list(load_data())
            raise SystemExit(rc)
        return

    ap = argparse.ArgumentParser(description="管理学术快报订阅邮箱")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="查看当前全部订阅邮箱")
    p_add = sub.add_parser("add", help="添加一个或多个邮箱（支持任意 QQ/163/Outlook/校园/Gmail 邮箱）")
    p_add.add_argument("emails", nargs="+")
    p_add.add_argument("--name", default="", help="备注名（可选）")
    p_rm = sub.add_parser("remove", help="彻底移除一个或多个邮箱")
    p_rm.add_argument("emails", nargs="+")
    p_en = sub.add_parser("enable", help="重新启用某个邮箱")
    p_en.add_argument("emails", nargs="+")
    p_dis = sub.add_parser("disable", help="暂停向某个邮箱发送（保留记录）")
    p_dis.add_argument("emails", nargs="+")

    args = ap.parse_args()
    data = load_data()
    if args.cmd == "list":
        cmd_list(data)
    elif args.cmd == "add":
        raise SystemExit(cmd_add(data, args.emails, args.name))
    elif args.cmd == "remove":
        raise SystemExit(cmd_remove(data, args.emails))
    elif args.cmd == "enable":
        raise SystemExit(cmd_toggle(data, args.emails, True))
    elif args.cmd == "disable":
        raise SystemExit(cmd_toggle(data, args.emails, False))


if __name__ == "__main__":
    main()
