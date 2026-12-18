"""Read native DWG inventory, or write only named records after a checked, non-overwriting edit."""
from pathlib import Path
import argparse,hashlib,json,os,subprocess,tempfile
if __package__:
    from .dwg_export import _node,_engine_ok,ENGINE,_publish
else:
    from dwg_export import _node,_engine_ok,ENGINE,_publish
ADAPTER=Path(__file__).with_suffix('.mjs').resolve()
def digest(data):
    return hashlib.sha256(data).hexdigest()
def _run(source,destination=None,plan=None):
    src=Path(source).absolute()
    if not src.is_file() or src.suffix.lower()!='.dwg':raise ValueError('请指定 DWG 原稿')
    if src.stat().st_size>64*1024**2:raise ValueError('大文件须单独验证')
    dst=Path(destination).absolute() if destination else None
    if dst:
        if dst.suffix.lower()!='.dwg': raise ValueError('请另存为 DWG')
        if dst.exists() or dst.is_symlink():raise FileExistsError('不覆盖原稿或已有版本')
        dst.parent.mkdir(parents=True,exist_ok=True)
    exe=_node()
    if not exe or not _engine_ok():raise RuntimeError('请检查 Node.js 与读写组件')
    env={k:v for k,v in os.environ.items() if k not in ('NODE_OPTIONS','NODE_PATH','NODE_DEBUG','NODE_COMPILE_CACHE','NODE_V8_COVERAGE','NODE_REDIRECT_WARNINGS')}
    raw=src.read_bytes()
    if plan is not None and plan['source']!=digest(raw):raise ValueError('输入版本已变化，请重新读取')
    with tempfile.TemporaryDirectory(prefix='dwg-native-',dir=dst.parent if dst else None) as tmp:
        job=Path(tmp).resolve()
        copy,request,result=[job/f for f in ('in.dwg','plan.json','new.dwg')]
        copy.write_bytes(raw)
        cmd=[str(exe),'--permission','--max-old-space-size=768']
        for f in [ADAPTER,ENGINE,copy]:cmd.append('--allow-fs-read='+str(f))
        if dst:
            request.write_text(json.dumps(plan,ensure_ascii=False,allow_nan=False),encoding='utf-8')
            cmd+=['--allow-fs-read='+str(request),'--allow-fs-write='+str(result)]
        cmd+=[str(ADAPTER),str(copy),str(request) if dst else 'inspect',str(result)]
        p=subprocess.run(cmd,cwd=job,env=env,capture_output=True,timeout=100,
                         creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if p.returncode:
            raise RuntimeError('DWG 原生读写未通过，未交付。'+p.stderr.decode('utf-8','replace')[:400])
        data=json.loads(p.stdout)
        if src.read_bytes()!=raw:raise ValueError('源文件已更新')
        if dst:
            final=result.read_bytes()
            if data['input']!=digest(raw) or data['result']!=digest(final) or final[:6]!=raw[:6]:
                raise ValueError('文件复核异常')
            _publish(dst,final)
        return data

def inspect_native(source):
    return _run(source)
def edit_native(source,destination,*,source_hash,edits):
    """Use SHA-256 from inspect_native and a list of {id,kind,set} changes."""
    if not edits or not destination:raise ValueError('需要新文件名和明确修改项')
    return _run(source,destination,{'source':source_hash,'edits':edits})
if __name__=='__main__':
    app=argparse.ArgumentParser(description='读取原生对象清单或按修改清单另存新版本')
    app.add_argument('source',type=Path)
    app.add_argument('--plan',type=Path)
    app.add_argument('--out',type=Path)
    args=app.parse_args()
    if bool(args.plan)!=bool(args.out):app.error('--plan 和 --out 须一起使用')
    try:
        if args.plan:
            job=json.loads(args.plan.read_text(encoding='utf-8-sig'))
            response=edit_native(args.source,args.out,source_hash=job['source'],edits=job['edits'])
        else:response=inspect_native(args.source)
        print(json.dumps(response,ensure_ascii=True,allow_nan=False))
    except (ValueError,KeyError,RuntimeError,OSError,subprocess.SubprocessError) as err:
        app.exit(1,str(err)+'\n')
