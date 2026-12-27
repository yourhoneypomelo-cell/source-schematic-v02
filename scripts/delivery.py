"""Bind optional source markers, verify a native result and atomically save it. No auto verdicts."""
from pathlib import Path
from decimal import Decimal
import hashlib
import re

from paperio import (require, relative, folder, source, load, encode, decode, save_text,
                     safe_pointer, get, case_id, digest)
from manuscript import fetch

TOKEN = re.compile(r"\[\[(ref|q|loc):([1-9][0-9]*)(?:\|([^\n]*?))?\]\](?!\])")
LEFTOVER = re.compile(r"\[\[(?:ref|q|loc):")


def expand(v, index, refs, path=""):
    """Substitute only author-specified references, never alter other numbers or fields."""
    if type(v) is list:
        return [expand(x,index,refs,path+"/"+str(i))for i,x in enumerate(v)]
    if type(v) is dict:
        return {k:expand(t,index,refs,path+"/"+safe_pointer(k))for k,t in v.items()}
    if type(v) is not str or not LEFTOVER.search(v):
        return v
    def replace(match):
        kind, key, phrase=match.groups()
        n=int(key)
        require(1<=n<=len(index["rows"]),path+" 未找到段 "+key)
        row=index["rows"][n-1]
        require(row["id"]==n,"索引次序异常，重新 start")
        if phrase is not None:
            require(phrase.strip() and "[[" not in phrase and "]]" not in phrase and phrase in row['text'],path+" 摘录不在指定段 "+key+"。回到原件核对，不要猜写")
        require(kind!="q" or phrase is not None,path+" q 标记需要逐字短引")
        at=row['file']+" "+row['loc']
        if row["heading"]and index.get("mode")!="compliance":
            at+="（"+row['heading']+"）"
        refs.append(dict(pointer=path,source=row["file"],where=row["loc"],row=n,kind=kind,
                         quote_checked=phrase is not None))
        if kind=="q":return phrase
        if kind=="loc" or phrase is None:return at
        return at+"「"+phrase+"」"
    result=TOKEN.sub(replace,v)
    require(not LEFTOVER.search(result),path+" 存在未展开的出处标记")
    return result


def same(a,b):
    return encode(a)==encode(b)


def shape(value, spec, loc, errors):
    """Check explicit common JSON Schema constraints. No external resolution or code evaluation."""
    if not isinstance(spec,dict):
        return
    rules={"object":type(value)is dict,"array":type(value)is list,"string":type(value)is str,
           "integer":type(value)is int or (type(value)is Decimal and value==value.to_integral_value()),
           "number":type(value) in (int,Decimal),"boolean":type(value)is bool,"null":value is None}
    family=spec.get("type")
    types=family if type(family) is list else [family]
    if types and all(type(k)is str and k in rules for k in types)and not any(rules[k]for k in types):
        errors.append(loc+" 需为 "+" 或 ".join(types))
        return
    choices=spec.get("enum")
    if isinstance(choices,list) and not any(same(value,x)for x in choices):
        errors.append(loc+" 的值不在枚举中")
    if "const" in spec and not same(value,spec["const"]):
        errors.append(loc+" 需符合固定值")
    if isinstance(value,dict):
        req=spec.get("required")
        if type(req)is list:
            for k in req:
                if type(k)is str and k not in value:
                    errors.append(loc+" 缺少 "+k)
        props=spec.get("properties",{})
        if type(props)is dict:
            for k,sub in value.items():
                if k in props:
                    shape(sub,props[k],loc+"/"+safe_pointer(k),errors)
                elif spec.get("additionalProperties")is False and "patternProperties"not in spec:
                    errors.append(loc+" 存在未许可字段 "+k)
    if type(value)is list:
        for i,x in enumerate(value):
            shape(x,spec.get("items"),loc+"/"+str(i),errors)
    if type(value) in (list,str):
        size="Items"if type(value)is list else"Length"
        for pre,yes in [("min",lambda v:len(value)>=v),("max",lambda v:len(value)<=v)]:
            b=spec.get(pre+size)
            if type(b)is int and not yes(b):
                errors.append(loc+" 未满足 "+pre+size)
    if type(value)in(int,Decimal):
        for k,ok in [("minimum",lambda b:value>=b),("maximum",lambda b:value<=b)]:
            if type(spec.get(k)) in (int,Decimal)and not ok(spec[k]):
                errors.append(loc+" 未满足 "+k)


def contract(case,doc):
    spec=case.get("output_contract")
    errors=[]
    required=[]
    if type(spec)is dict:
        candidate=next((spec[k]for k in ("json_schema","schema","result_schema")if type(spec.get(k))is dict),None)
        if "properties"in spec or "type"in spec or "required"in spec:
            shape(doc,spec,"$",errors)
        if candidate is not None:
            props=candidate.get("properties")
            needed=candidate.get("required")
            if (type(props)is dict and "case_id"in props)or(type(needed)is list and "case_id"in needed):
                shape(doc,candidate,"$",errors)
        explicit=False
        for key in ("required","required_fields","required_keys","required_top_level","required_top_level_keys"):
            if type(spec.get(key)) is list:
                explicit=True
                required+=spec[key]
        if not explicit and type(spec.get("fields")) is list:
            required+=spec["fields"]
        if not explicit and type(spec.get("fields"))is dict:
            required+=[k for k,v in spec["fields"].items() if type(v)is dict and v.get("required")is True]
    elif type(spec)is list:
        required+=spec
    checked=[]
    for item in required:
        if type(item)is dict:
            if item.get("required")is False:
                continue
            k=item.get("name",item.get("key",item.get("field")))
        else:
            k=item
        if type(k)is not str or not k or (k not in doc and not re.fullmatch(r"[\w-]{1,80}",k)):
            continue
        checked.append(k)
        if k not in doc:
            errors.append("$ 缺少 "+k)
        elif isinstance(item,dict):
            shape(doc[k],item,"$/"+k,errors)
    require(not errors,"；".join(list(dict.fromkeys(errors))[:14]))
    if checked:
        print("已核明列顶层键 "+", ".join(dict.fromkeys(checked))[:360])
    else:
        print("没有独立识别完整必填清单。按真实契约逐项回查，不能据此称格式符合。")


def ids(values, field, which):
    require(type(values)is list,which+" 需为数组")
    found=[]
    for i,row in enumerate(values):
        key=row if field=="."else get(row,field if field.startswith("/") else "/"+safe_pointer(field))
        require(type(key)is int or (type(key)is str and key.strip()),f"{which} 第 {i+1} 项缺少有效标识")
        found.append(key)
    return found


def covers(case,doc,task,exact=False):
    for ip,op,ik,ok in task:
        want=ids(get(case,ip),ik,"任务")
        got=ids(get(doc,op),ok,"交件")
        require(len(set(want))==len(want),"任务标识不唯一，不能猜测对应")
        if not want:
            require(not got, "输入列表为空，交付却有对应项")
            print("两个指定列表均为空，未检查其他内容。")
            continue
        present=set(got)
        missing=[v for v in want if v not in present]
        require(not missing,"交件没有落点的检查项 "+encode(missing)[:300])
        if exact:
            require(len(got)==len(present),"覆盖表出现重复标识。只有要求逐项唯一时才用 --exact")
            require(not present-set(want),"覆盖表含未知检查标识")
            print("按键逐项对应",len(want),"项，未核语义")
            continue
        print("检查项标识可寻",len(want),"项。允许一项多处证据，仍须逐项判断内容。")
        if set(got)-set(want):
            print("注意　还有任务清单之外的标识，请核对来源。")


def state(d):
    v=d.get("status",d.get("run_status",d.get("状态","")))
    if type(v)is dict:v=v.get("code",v.get("state",""))
    return str(v).strip().casefold()


def unresolved(obj):
    if type(obj)is dict:return any(unresolved(x)for x in obj.values())
    if type(obj)is list:return any(unresolved(x)for x in obj)
    return type(obj)is str and LEFTOVER.search(obj)


def attachments(root,paths):
    out=[]
    for name in dict.fromkeys(paths):
        require(name.casefold()!="result.json","结果不能充当自身附件")
        p=relative(root,name)
        dest=root/"result.json"
        require(not dest.exists()or not dest.samefile(p),"附件不能是结果文件的别名")
        out.append((name,digest(p)))
    return out


def deliver(args,inp,work,out):
    mode=args.command
    result=out/"result.json"
    case=load(inp/"case.json")
    original=case_id(case)
    refs=[]
    if mode=="save":
        path=args.draft or work.parent/"draft.json"
        require(path.resolve()!=result.resolve(),"请把草稿放在工作区，勿先覆写成品")
        obj=load(path)
        require(type(obj)is dict,"结果顶层需为 JSON 对象")
        if "case_id" not in obj:
            obj={"case_id":original,**obj}
        if unresolved(obj):
            index=fetch(inp,work)
            obj=expand(obj,index,refs)
    else:
        obj=load(result)
    require(type(obj)is dict and same(obj.get("case_id"),original),"case_id 或类型与原件不符")
    require(not unresolved(obj),"尚有未展开的索引标记")
    require(len(obj)>1,"交件只有 case_id，需实际结果或说明缺口")
    contract(case,obj)
    covers(case,obj,args.cover)
    covers(case,obj,args.exact,True)
    names=list(args.need)
    for ptr in args.artifact:
        value=get(obj,ptr)
        require(type(value)is str,"附件位置不是相对路径 "+ptr)
        names.append(value)
    for ptr in args.present:
        v=get(obj,ptr)
        require(v is not None and (type(v)not in(str,list,dict) or (v.strip() if type(v)is str else v)),
                "指定位置为空 "+ptr)
    before=attachments(out,names)
    journal=work/"receipt.json"
    if mode=="save":
        folder(work,True)
        folder(out,True)
        text=encode(obj,pretty=True)+"\n"
        require(same(decode(text),obj),"序列化后内容发生变化")
        old=None
        if result.exists() or result.is_symlink():
            prior=source(result).read_bytes()
            if prior==text.encode("utf-8"):
                print("交件已相同，保留原件。")
            else:
                require(args.replace,"已有不同结果，先核对。确需替换时显式加 --replace")
                saved=load(result)
                require(type(saved)is dict and same(saved.get("case_id"),original),"旧结果属于其他案例，请分开交付")
                finished={"ok","success","complete","completed","done","成功","完成"}
                require(state(saved)not in finished or state(obj)in finished,"不以非完成状态覆盖已有完成版。请保留副本并人工核对。")
                old=work/("prior-"+hashlib.sha256(prior).hexdigest()[:20]+".json")
                if old.exists():
                    require(source(old).read_bytes()==prior,"备份冲突")
                else:
                    with old.open("xb")as f:f.write(prior)
                require(old.read_bytes()==prior,"旧件备份未核实")
        if not result.exists()or old is not None:
            save_text(result,text,replace=(old is not None))
        require(same(load(result),obj),"重新读取的结果与草稿不一致")
        if old:print("旧件保留在",old)
    require(before==attachments(out,names),"保存期间附件发生变化，请回查")
    current=digest(result)
    if mode=="save":
        payload=dict(case_id=original,case_sha256=digest(inp/"case.json"),sha256=current,
                     bindings=refs,artifacts=before)
        if refs:
            payload["sources"]=index["files"]
        save_text(journal,encode(payload,True)+"\n")
        print("从索引展开",len(refs),"处定位，逐字校对",sum(x["quote_checked"] for x in refs),"处。")
    elif journal.is_file():
        note=load(journal)
        require(note.get("sha256")==current,"结果与最后一次 save 不同。请复核最终文件，旧证据记录不能沿用")
        require(note.get("case_sha256")==digest(inp/"case.json"),"案例已变，旧回执失效")
        if note.get("sources"):
            require(fetch(inp,work)["files"]==note["sources"],"证据来源版本变化")
        for name,old_sha in note.get("artifacts",[]):
            require(attachments(out,[name])==[(name,old_sha)],"成品附件已变 "+name)
        print("与本地保存记录一致。")
    else:
        print("没有对应的本地保存记录，未验证来源绑定。")
    print("已回读",result,"状态",state(obj)or"按原约定复核","指定附件",len(before),"SHA256",current)
    print("核验只覆盖已识别的格式、指定位置和字面出处。仍需查看原件、语义、实际完成范围和未核项。")
