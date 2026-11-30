# -*- coding: utf-8 -*-
"""2026-08-29 issue 13:50/14:03：文献矩阵自动预填。

数据源：scanner 扫描的 内容简介.md（citation/intro/related，均由往期任务基于全文撰写）＋
文件名关键词 ＋ 配套详解首段。仅预填 userdata 中尚无矩阵数据的论文正本
（不覆盖手填值），并写 matrix_auto=True 标记（手动保存后由 data.py 清除）。
用法：python matrix_autofill.py [--apply]   （默认预览不写盘）
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scanner  # noqa: E402
import data as udata  # noqa: E402

# 材料识别表：(显示名, 命中模式列表)；先匹配者优先（长词在前防短词吞并）
MATERIALS = [
    ("CaSiO3玻璃/硅酸盐", ["CaSiO3", "CaSiO₃"]),
    ("方解石(CaCO3)", ["方解石", "CaCO3", "CaCO₃"]),
    ("钠长石", ["钠长石", "albite"]),
    ("GeO2", ["GeO2", "GeO₂"]),
    ("镁橄榄石(Mg2SiO4)", ["镁橄榄石", "forsterite", "Mg2SiO4", "Mg₂SiO₄"]),
    ("bridgmanite/硅酸盐", ["bridgmanite", "后尖晶石", "布里奇曼石"]),
    ("MgO", ["MgO"]),
    ("FeO", ["FeO"]),
    ("FeOOH", ["FeOOH"]),
    ("超离子冰/水", ["超离子", "superionic"]),
    ("水/冰", ["水的高压", "冰", "H2O", "水-", "-水", "冰VII", "冰Ⅶ", "液态水", "水的"]),
    ("TATB", ["TATB"]),
    ("LX-14/HMX炸药", ["LX-14", "HMX", "RDX"]),
    ("B4C", ["B4C", "B₄C", "碳化硼"]),
    ("h-BN/BN", ["氮化硼", "BN", "h-BN"]),
    ("石英(α/熔融)", ["石英", "熔融硅", "quartz", "SiO2", "SiO₂"]),
    ("LiF", ["LiF"]),
    ("LiH", ["LiH"]),
    ("LiD", ["LiD"]),
    ("无定形碳", ["无定形碳", "amorphous"]),
    ("C-H-O/PET", ["C-H-O", "CHO", "PET"]),
    ("金刚石", ["金刚石", "diamond", "Diamond"]),
    ("碳/石墨", ["液碳", "石墨", "碳的"]),
    ("氘(D2)", ["氘", "D2", "deuterium"]),
    ("氢(H2)", ["氢", "hydrogen", "H2"]),
    ("氦(He)", ["氦", "helium"]),
    ("氖(Ne)", ["氖", "neon"]),
    ("铝(Al)", ["铝", "Al Hugoniot"]),
    ("铁(Fe)", ["铁", "iron"]),
    ("SiC", ["SiC"]),
    ("钛(Ti)", ["钛", "titanium"]),
    ("硅(Si)", ["硅片", "单晶硅"]),
    ("锶(Sr)", ["锶"]),
    ("钯(Pd)", ["钯"]),
    ("金(Au)", ["黄金", "金箔", "gold"]),
    ("氢化物", ["氢化物"]),
]

FACILITIES = [
    ("NIF", ["NIF"]), ("OMEGA/OMEGA-EP", ["OMEGA", "Omega"]),
    ("Z装置", ["Z装置", "Z machine", "Z-pinch", "Z 装置", "Sandia"]),
    ("PALS", ["PALS"]), ("LMJ", ["LMJ"]), ("EuXFEL", ["EuXFEL", "XFEL"]),
    ("LULI", ["LULI"]), ("Orion", ["Orion"]), ("VULCAN", ["VULCAN"]),
    ("GEKKO-XII", ["GEKKO"]), ("神光/SG", ["神光", "SG20", "SG-", "SGIII", "SG-III"]),
    ("Janus", ["Janus"]), ("Titan", ["Titan"]), ("e-lab/静高压DAC", ["DAC", "金刚石压腔"]),
]

METHODS = [
    ("解析/摄动理论", ["摄动", "自相似", "Guderley", "解析理论"]),
    ("ext-FPMD", ["ext-FPMD", "extended FPMD", "扩展第一性原理", "Kohn-Sham 高能"]),
    ("第一性原理/DFT", ["DFT", "第一性原理", "first-principles", "PBE", "分子动力学"]),
    ("PIMC", ["PIMC"]), ("QEOS/解析模型", ["QEOS", "解析模型", "本构"]),
    ("MULTI", ["MULTI"]), ("FLASH", ["FLASH"]), ("HYDRA", ["HYDRA"]),
    ("HELIOS", ["HELIOS"]), ("机器学习/深度学习", ["机器学习", "神经网络", "深度学习", "深度展开"]),
    ("贝叶斯推断", ["贝叶斯", "Bayesian"]),
]

DIAGS = [
    ("VISAR", ["VISAR", "DISAR", "IDVI", "干涉测速", "速度干涉"]),
    ("SOP测温", ["SOP", "高温计", "pyrometry", "发黑体"]),
    ("原位XRD", ["XRD", "X射线衍射", "衍射"]),
    ("XRTS", ["XRTS", "散射"]),
    ("X射线照相", ["X射线照相", "照相", "radiograph", "成像"]),
    ("反射率/光学", ["反射率", "折射率", "消光"]),
    ("光谱/吸收", ["光谱", "吸收谱", "发射谱", "不透明度", "拉曼"]),
    ("EXAFS", ["EXAFS", "XAFS"]),
    ("电导率", ["电导率", "导电"]),
]

PRESSURE_RX = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:[–—~至-]\s*(\d+(?:\.\d+)?)\s*)?(TPa|GPa|Mbar|Mb|TPa级|百万大气压)"
    r"|至\s*(\d+(?:\.\d+)?)\s*(TPa|GPa|Mbar)"
    r"|(\d+(?:\.\d+)?)\s*[–—~-]\s*(\d+(?:\.\d+)?)\s*(Mbar|GPa|TPa)")


def _pat_find(text, p):
    """ASCII 模式按词边界匹配（防 Fe 撞 FeO、Al 撞 Al2O3），中文用普通 find。"""
    if re.fullmatch(r"[A-Za-z0-9α-ωΑ-Ω₂₄₃\-]+", p):
        m = re.search(r"(?<![A-Za-z0-9])" + re.escape(p) + r"(?![A-Za-z0-9])", text)
        return m.start() if m else -1
    return text.find(p)


def first_position(text, table):
    """表内所有模式在 text 中的最早命中（按位置排序，防短词/关联文本误吞）。"""
    best = []
    for name, pats in table:
        for p in pats:
            i = _pat_find(text, p)
            if i >= 0:
                best.append((i, name))
    if not best:
        return []
    best.sort()
    seen, out = set(), []
    for _, name in best:
        if name not in seen:
            seen.add(name)
            out.append(name)
    return out


def extract_pressure(intro, blob):
    """压力范围：简介优先于全文块；块内 范围 > 「至 X」> 单值；剥除 ±/( ) 不确定度。"""
    def one(text):
        text = (text or "").replace("**", "")
        m = re.search(r"(\d+(?:\.\d+)?)\s*[–—~]\s*(\d+(?:\.\d+)?)\s*(TPa|GPa|Mbar)", text)
        if m:
            return f"{m.group(1)}–{m.group(2)} {m.group(3)}"
        m = re.search(r"至\s*(\d+(?:\.\d+)?)(?:\s*[±(]\s*\d+(?:\.\d+)?)?\s*(TPa|GPa|Mbar)", text)
        if m:
            return f"至 {m.group(1)} {m.group(2)}"
        m = re.search(r"(\d+(?:\.\d+)?)(?:\s*[±(]\s*\d+(?:\.\d+)?)?\s*(TPa|GPa|Mbar)", text)
        if m:
            v, u = float(m.group(1)), m.group(2)
            if u == "GPa":
                v /= 1000
            elif u == "Mbar":
                v /= 10
            if v > 50:      # 单值 >50 TPa 多为误抓（数值串/表格跨距），实验室与常规理论域远低于此
                return ""
            return f"{m.group(1)} {m.group(2)}"
        return ""
    return one(intro) or one(blob)


def first_sentence(text, maxlen=100):
    text = re.sub(r"\s+", " ", text or "").strip()
    for sep in ["。", "；", "; ", ". "]:
        if sep in text:
            text = text.split(sep)[0] + "。"
            break
    return text[:maxlen].rstrip("，,； ") + ("…" if len(text) > maxlen else "")


def find_all(hay, table):
    hits = []
    for name, pats in table:
        if any(p in hay for p in pats):
            hits.append(name)
    return hits


def extract(p):
    kw = p.get("keywords") or ""
    intro = p.get("intro") or ""
    related = p.get("related") or ""
    cite = p.get("citation") or ""
    blob = kw + "\n" + intro + "\n" + related
    rtype = p.get("rtype") or "experiment"

    # 材料按 文件名关键词 > 简介 > 关联 > 引用串 的优先级，同级按文中出现位置
    material = ""
    for text in (kw, intro, related, cite):
        hits = first_position(text, MATERIALS)
        if hits:
            material = hits[0]
            break

    pressure = extract_pressure(intro, blob)

    if rtype in ("theory", "simulation"):
        facs = first_position(blob, METHODS) or first_position(cite, METHODS)
        facs += [f for f in first_position(blob, FACILITIES) if f not in facs][:1]  # 涉及实验装置也带出
    else:
        facs = first_position(blob, FACILITIES) or first_position(cite, FACILITIES)
        if not facs:
            facs = first_position(cite, METHODS)
    facility = "＋".join(facs[:3])[:60]

    diags = first_position(blob, DIAGS)
    if not diags and rtype == "experiment":
        diags = first_position(cite, DIAGS)
    diagnostics = "＋".join(diags[:4])[:60]

    result = first_sentence(intro or related, 100)
    return {"type": rtype if rtype in ("theory", "simulation", "experiment") else "experiment",
            "material": material, "pressure": pressure, "facility": facility,
            "diagnostics": diagnostics, "result": result}


def main(apply=False):
    phd, _ = scanner.scan_phd()
    scan = scanner.scan_topics(phd)
    doc = udata.load()
    fills, preview = {}, []
    for t in scan:
        if t["id"] in ("课题组论文", "课题组毕业论文") or t["id"].startswith("课程资料"):
            continue  # 例外文件夹（组内学位论文+组发表论文+课程课件，不入矩阵对比；2026-09-08 改名并兼容旧名/新增课程资料）
        for p in t["papers"]:
            if p.get("is_sm") or p.get("is_dup") or p.get("is_thesis"):
                continue
            if "组内文档" in p["file"]:
                continue  # 2026-09-05：组内实验文档（如 19_HOPG）不计文献正本，不入矩阵
            rec = doc["papers"].get(p["file"], {})
            if any(str(v).strip() for v in (rec.get("matrix") or {}).values()):
                continue  # 已有手填值，跳过
            m = extract(p)
            if not any(v for k, v in m.items() if k != "type"):
                continue
            fills[p["file"]] = m
            preview.append((t["id"], p["file"], m))
    print(f"预填 {len(fills)} 篇（预览前 25 条）")
    for tid, f, m in preview[:25]:
        print(f"[{tid[:12]}] {f[:44]}\n    材料={m['material']} | 压力={m['pressure']} | "
              f"装置={m['facility']} | 诊断={m['diagnostics']}\n    结论={m['result']}")
    if apply:
        with udata._lock:
            doc = udata.load()
            for f, m in fills.items():
                rec = doc["papers"].setdefault(f, {})
                if any(str(v).strip() for v in (rec.get("matrix") or {}).values()):
                    continue
                rec["matrix"] = m
                rec["matrix_auto"] = True
                rec["updated"] = udata._now()
            udata._save_locked(doc)
        print("已写入 userdata.json（matrix_auto=True）")
    else:
        print("（预览模式，未写盘；加 --apply 生效）")


if __name__ == "__main__":
    main(apply="--apply" in sys.argv)
