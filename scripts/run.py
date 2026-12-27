"""A local manuscript workbench. All defaults can be overridden on the command line."""
from pathlib import Path
import argparse
import sys

sys.dont_write_bytecode=True
from paperio import separated, folder, regular
from manuscript import build, fetch, read_rows, TOPICS
from delivery import deliver


class Once(argparse.Action):
    def __call__(self, parser, ns, value, option_string=None):
        used=getattr(ns,"_assigned",set())
        if self.dest in used:
            parser.error(option_string+" 重复")
        used.add(self.dest)
        ns._assigned=used
        setattr(ns,self.dest,value)


def parser():
    p=argparse.ArgumentParser(description="定位原文、检查证据并保存按实际任务完成的使用成果。",allow_abbrev=False)
    sub=p.add_subparsers(dest="command",required=True)
    common=argparse.ArgumentParser(add_help=False,allow_abbrev=False)
    common.add_argument("--input",type=Path,default=Path("/input"),action=Once)
    common.add_argument("--work",type=Path,default=Path("/app/work"),action=Once)
    common.add_argument("--out",type=Path,default=Path("/app/output"),action=Once)
    def option(n,txt):
        return sub.add_parser(n,parents=[common],help=txt,allow_abbrev=False)
    start=option("start","先读任务、字段和材料，建立可从原文回查的段号")
    start.add_argument("--mode",choices=list(TOPICS),default="general",action=Once)
    start.add_argument("--ocr",type=int,choices=range(0,13),default=0,action=Once,
                       help="可选，尝试的空白或稀疏页与单图数量上限，默认不 OCR")
    start.add_argument("--lang",default="eng",action=Once)
    see=option("read","读取闭区间内的段落")
    see.add_argument("start",type=int)
    see.add_argument("end",type=int,nargs="?")
    pick=option("pick","按给定顺序读多处编号，例如 pick 3 80 250")
    pick.add_argument("ids",nargs="+",type=int)
    find=option("find","按关键词查找，并显示同一文件中的邻段")
    find.add_argument("terms",nargs="+")
    find.add_argument("--file",action=Once)
    find.add_argument("--all",action="store_true",help="要求同一段包含所有关键词")
    find.add_argument("--start",type=int,default=1,action=Once)
    find.add_argument("--context",type=int,default=1,choices=range(7),action=Once)
    for view in (see,find,pick):
        view.add_argument("--limit",type=int,default=8500,action=Once)
    save=option("save","将工作草稿写为正式的 result.json 并读回")
    save.add_argument("draft",nargs="?",type=Path,help="默认工作目录下 draft.json")
    save.add_argument("--replace",action="store_true",help="确认需替换，先在工作目录备份同一案例的旧件")
    check=option("check","核对已经落盘的交件")
    for cmd in (save,check):
        cmd.add_argument("--need",action="append",default=[],help="交件目录的非空附件，可重复")
        cmd.add_argument("--artifact",action="append",default=[],help="保存着附件相对路径的 JSON Pointer")
        cmd.add_argument("--present",action="append",default=[],help="手动指定一处必须非空的 JSON Pointer")
        cmd.add_argument("--cover",nargs=4,metavar=("INPUT","RESULT","SOURCE_ID","RESULT_ID"),
                         action="append",default=[],help="检查指定任务列表中的标识是否均在交件列表中出现，标量列表用 .")
        cmd.add_argument("--exact",nargs=4,metavar=("INPUT","RESULT","SOURCE_ID","RESULT_ID"),
                         action="append",default=[],help="同 --cover，但要求标识一一对应，不允许遗漏、重复或多余标识")
    return p


def main():
    args=parser().parse_args()
    inp,work,out=args.input,args.work/"evidence",args.out
    try:
        separated(inp,work,out)
        folder(inp)
        for path in (args.work,work,out):
            if path.exists()or path.is_symlink():
                folder(path)
        if args.command=="start":
            build(inp,work,args)
        elif args.command in ("find","read","pick"):
            read_rows(fetch(inp,work),args)
        else:
            deliver(args,inp,work,out)
        return 0
    except (OSError,ValueError,TypeError,KeyError,IndexError,RecursionError,OverflowError) as exc:
        print("未完成　"+str(exc),file=sys.stderr)
        return 1


if __name__=="__main__":
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,"reconfigure"):stream.reconfigure(encoding="utf-8")
    sys.exit(main())
