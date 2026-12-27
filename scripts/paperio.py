"""Shared file and JSON operations for an offline, single-case research task."""
from pathlib import Path
from decimal import Decimal
import hashlib
import json
import os
import re
import stat
import tempfile


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, "JSON 重复键 " + key)
        obj[key] = value
    return obj


def invalid(value):
    raise ValueError("JSON 非有限数 " + value)


def decode(text):
    return json.loads(text, object_pairs_hook=unique, parse_float=Decimal, parse_constant=invalid)


def encode(x, pretty=False, depth=0):
    """Serialize Decimal as numbers, never via binary float."""
    if isinstance(x, Decimal):
        require(x.is_finite(), "不能写入非有限数")
        s = str(x)
        return s if any(c in s for c in ".eE") else s + ".0"
    if type(x) not in (dict, list):
        return json.dumps(x, ensure_ascii=False, allow_nan=False)
    if type(x) is list:
        items = [encode(v, pretty, depth+1) for v in x]
        left, right = "[", "]"
    else:
        items = [encode(k) + (": " if pretty else ":") + encode(v, pretty, depth+1) for k, v in x.items()]
        left, right = "{", "}"
    if not pretty or not items:
        return left + ",".join(items) + right
    sep = "\n" + "  " * depth
    indent = sep + "  "
    return left + indent + ("," + indent).join(items) + sep + right


def regular(p):
    st = p.lstat()
    require(not stat.S_ISLNK(st.st_mode) and not (getattr(st, "st_file_attributes", 0) & 1024),
            "请勿使用链接或重解析点 " + str(p))
    return st


def source(p):
    st = regular(p)
    require(stat.S_ISREG(st.st_mode), "需要普通文件 " + str(p))
    return p


def relative(root, path):
    require(type(path) is str and path and not {".", "..", ""}.intersection(path.split("/"))
            and "\\" not in path and ":" not in path, "需要目录内相对文件名 " + str(path))
    p = root
    for piece in path.split("/"):
        p = p / piece
        regular(p)
    require(source(p).stat().st_size > 0, "空文件 " + path)
    return p


def folder(p, make=False):
    if make:
        p.mkdir(parents=True, exist_ok=True)
    require(stat.S_ISDIR(regular(p).st_mode), "需要普通目录 " + str(p))
    return p


def separated(inp, workspace, out):
    loc = [p.resolve() for p in (inp, workspace, out)]
    require(len(set(loc)) == 3 and all(p not in q.parents for p in loc for q in loc if p != q),
            "输入、工作目录和正式交件目录应分开")


def digest(p):
    h = hashlib.sha256()
    with source(p).open("rb") as f:
        for chunk in iter(lambda: f.read(262144), b""):
            h.update(chunk)
    return h.hexdigest()


def load(p):
    return decode(source(p).read_text(encoding="utf-8-sig"))


def save_text(p, text, replace=True):
    folder(p.parent, True)
    if p.exists() or p.is_symlink():
        require(replace, "文件已存在 " + str(p))
        source(p)
    data = text.encode("utf-8")
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=p.parent, delete=False) as f:
            tmp = Path(f.name)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        require(tmp.read_bytes() == data, "临时写入失败")
        if replace:
            os.replace(tmp, p)
        else:
            os.link(tmp, p)
        require(p.read_bytes() == data, "回读不一致 " + str(p))
    finally:
        if tmp is not None and tmp.exists():
            tmp.unlink()


def case_id(case):
    require(type(case) is dict, "case.json 不是对象")
    for field in ("case_id", "caseId", "id"):
        if field in case:
            v = case[field]
            require(type(v) is int or (type(v) is str and v.strip()), "无效的案例标识")
            return v
    raise ValueError("无 case_id，请直接核实输入，不能自编")


def safe_pointer(s):
    return str(s).replace("~", "~0").replace("/", "~1")


def get(obj, pointer):
    require(pointer == "" or (pointer.startswith("/") and not re.search(r"~(?![01])", pointer)),
            "无效 JSON Pointer " + pointer)
    for name in pointer.split("/")[1:]:
        k = name.replace("~1", "/").replace("~0", "~")
        if type(obj) is dict and k in obj:
            obj = obj[k]
        elif type(obj) is list and re.fullmatch(r"0|[1-9][0-9]*", k) and int(k) < len(obj):
            obj = obj[int(k)]
        else:
            raise ValueError("缺少字段 " + pointer)
    return obj


def clip(text, cap):
    if len(text) <= cap:
        return text
    marker = "\n…仅截取首尾，需补读原件…\n"
    left = max(1, (cap-len(marker))*2//3)
    tail = max(1, cap-len(marker)-left)
    return text[:left] + marker + text[-tail:]
