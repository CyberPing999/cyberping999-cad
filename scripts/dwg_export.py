"""Offline DXF -> DWG -> fresh DXF check, with no overwrite or web upload."""
import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import ezdxf
if __package__:
    from .dim_assoc import audit_links
    from .text_position import sync_text_origins
else:
    from dim_assoc import audit_links
    from text_position import sync_text_origins

VERSIONS={'R2010':'AC1024','R2013':'AC1027','R2018':'AC1032'}
ROOT=Path(__file__).resolve().parent
ENGINE=ROOT/'vendor'/'acad-ts.mjs'
ENGINE_SHA256='69d6f4eb12adb740007bf986bc320ae50fc46eec2f993258f173da0e3fdb55c9'
ADAPTER=ROOT/'dwg_io.mjs'

def _engine_ok():
    return (ENGINE.is_file() and ADAPTER.is_file() and
            hashlib.sha256(ENGINE.read_bytes()).hexdigest()==ENGINE_SHA256)

def _node():
    override=os.getenv('PING999_NODE')
    if override:
        path=Path(override)
        return path.resolve() if path.is_absolute() and path.is_file() else None
    # Never search for programs inside the customer folder.
    for entry in os.get_exec_path():
        if not Path(entry).is_absolute() or Path(entry).resolve()==Path.cwd().resolve(): continue
        exe=Path(entry)/('node.exe' if os.name=='nt' else 'node')
        if exe.is_file() and os.access(exe,os.X_OK): return exe.resolve()
    return None

def _powershell():
    return Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'

def available():
    """Prefer the bundled JS engine. External readers require explicit configuration."""
    tools={}
    node=_node()
    if node and _engine_ok():
        tools['acadts']=node
    for key,var in [('oda','CAD_ORDER_ODA'),('acadsharp','CAD_ORDER_ACADSHARP')]:
        exe=Path(os.environ.get(var,''))
        if not exe.is_absolute() or not exe.is_file(): continue
        if key=='acadsharp':
            if os.name!='nt' or exe.name.lower()!='acadsharp.dll' or not _powershell().is_file(): continue
        elif not os.access(exe,os.X_OK): continue
        tools[key]=exe.resolve()
    return tools

def _tools(backend):
    tools=available()
    if backend!='auto': tools={k:v for k,v in tools.items() if k==backend}
    if not tools:
        if not _engine_ok(): raise RuntimeError('内置 DWG 组件缺失或校验失败，请从已保存版本恢复。')
        if not _node(): raise RuntimeError('缺少 Node.js 运行环境。请使用 Node.js 22.13 以上版本或通过 PING999_NODE 指定绝对路径。')
        raise RuntimeError('所选 DWG 组件不可用。')
    return tools

# Arguments are supplied as environment variables, never interpolated as shell code.
_PS=r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[void][Reflection.Assembly]::LoadFrom($env:CAD_LIB)
if ($env:CAD_DIR -eq 'DWG') {
    $reader=[ACadSharp.IO.DxfReader]::new($env:CAD_IN)
} else {
    $reader=[ACadSharp.IO.DwgReader]::new($env:CAD_IN)
}
try { $doc=$reader.Read() } finally { $reader.Dispose() }
if ($env:CAD_DIR -eq 'DWG') {
    $doc.Header.Version=[Enum]::Parse($doc.Header.Version.GetType(),$env:CAD_VER)
    $writer=[ACadSharp.IO.DwgWriter]::new($env:CAD_OUT,$doc)
} else {
    $writer=[ACadSharp.IO.DxfWriter]::new($env:CAD_OUT,$doc,$false)
}
try { $writer.Write() } finally { $writer.Dispose() }
"""

def _convert(tool,executable,source,directory,kind,version,*,verify=False):
    directory.mkdir()
    output=directory/('model.'+kind.lower())
    env=os.environ.copy()
    if tool=='acadts':
        if not _engine_ok(): raise RuntimeError('内置 DWG 组件校验失败')
        for key in ('NODE_OPTIONS','NODE_PATH','NODE_COMPILE_CACHE','NODE_V8_COVERAGE','NODE_REDIRECT_WARNINGS'):
            env.pop(key,None)
        cmd=[str(executable),'--permission','--allow-fs-read='+str(ADAPTER),
             '--allow-fs-read='+str(ENGINE),'--allow-fs-read='+str(source),
             '--allow-fs-write='+str(output),str(ADAPTER),str(source),str(output),VERSIONS[version],'verify' if verify else 'convert']
    elif tool=='acadsharp':
        env.update(CAD_LIB=str(executable),CAD_IN=str(source),CAD_OUT=str(output),
                   CAD_DIR=kind,CAD_VER=VERSIONS[version])
        cmd=[str(_powershell()),'-NoLogo','-NoProfile','-NonInteractive','-Command',_PS]
    elif tool=='oda':
        cmd=[str(executable),str(source.parent),str(directory),'ACAD'+version[1:],kind,'0','0',source.name]
    else:
        raise ValueError('转换器无效')
    proc=subprocess.run(cmd,cwd=directory,env=env,capture_output=True,timeout=120,
                        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if proc.returncode:
        detail=(proc.stderr or proc.stdout).decode('utf-8','replace').strip()[:400]
        if 'bad option: --permission' in detail:
            raise RuntimeError('需要支持权限限制的 Node.js 22.13 或更新版本')
        raise RuntimeError(f'{tool} 转换至 {kind} 失败 ({proc.returncode}) {detail}')
    files=[p for p in directory.iterdir() if p.name.lower()==output.name]
    if len(files)!=1 or not files[0].is_file() or files[0].is_symlink() or not files[0].stat().st_size:
        raise RuntimeError(f'{tool} 没有写出 {kind}')
    if files[0].name != output.name and not output.exists():
        files[0].rename(output)
    return output

def _num(value):
    n=float(value)
    if not math.isfinite(n): raise ValueError('非有限数值')
    return round(n,6)

def _vec(v):
    return tuple(_num(x) for x in v)

def _text(s):
    return s.replace('%%c','Ø').replace('%%C','Ø').replace('∅','Ø')

def _key(e):
    k=e.dxftype()
    d=e.dxf
    h=(k,d.layer.casefold(),bool(d.invisible))
    if k in ('TEXT','MTEXT'): h+=(d.style.casefold(),)
    if k=='POINT': return h+(_vec(d.location),)
    if k in ('SOLID','TRACE','3DFACE'):
        return h+tuple(_vec(getattr(d,'vtx'+str(i))) for i in range(4))
    if k=='LINE': return h+tuple(sorted((_vec(d.start),_vec(d.end))))
    if k in ('CIRCLE','ARC'):
        h+=(_vec(d.center),_num(d.radius),_vec(d.extrusion))
        return h+((_num(d.start_angle)%360,_num(d.end_angle)%360) if k=='ARC' else ())
    if k=='LWPOLYLINE':
        return h+(e.closed,_num(d.elevation),_num(d.const_width),tuple(map(_vec,e.get_points('xyseb'))))
    if k=='TEXT':
        align,pt,second=e.get_placement()
        return h+(_text(e.plain_text()),str(align),_vec(pt),_vec(second) if second is not None else (),
                  _num(d.height),_num(d.rotation)%360)
    if k=='MTEXT':
        return h+(_text(e.plain_text()),_vec(d.insert),_num(d.char_height),_num(e.get_rotation())%360)
    if k=='DIMENSION':
        typ=e.dimtype
        points={0:(2,3),1:(2,3),3:(4,),4:(4,)}.get(typ,())
        h+=(typ,_text(d.text or '<>'),_vec(d.defpoint),_vec(d.text_midpoint))
        if points:
            h+=(_num(e.get_measurement()),tuple(_vec(getattr(d,'defpoint'+str(i))) for i in points))
        b=e.get_geometry_block()
        labels=tuple(sorted(_text(t.plain_text()) for t in b if t.dxftype() in ('TEXT','MTEXT'))) if b else ()
        return h+(labels,)
    if k=='INSERT':
        return h+(d.name.casefold(),_vec(d.insert),_num(d.rotation)%360,_num(d.xscale),_num(d.yscale),
                  tuple(sorted((t.dxf.tag,t.dxf.text) for t in e.attribs)))
    if k=='ELLIPSE':
        return h+(_vec(d.center),_vec(d.major_axis),_num(d.ratio),_num(d.start_param),_num(d.end_param))
    if k=='SPLINE':
        return h+(d.degree,tuple(map(_vec,e.control_points)),tuple(map(_vec,e.fit_points)))
    return h

def _text_origins(doc):
    # get_placement() alone returns the justification anchor, omitting the
    # baseline start that some viewers use until a text entity is edited.
    return Counter((b.name.casefold(),_key(e),_vec(e.dxf.insert))
                   for b in doc.blocks for e in b.query("TEXT")
                   if e.dxf.halign in (0,1,2) and (e.dxf.halign or e.dxf.valign))

def inspect_dxf(file):
    doc=ezdxf.readfile(file)
    audit=doc.audit()
    if audit.errors or audit.fixes:
        raise ValueError(f'DXF 回读存在 {len(audit.errors)} 个错误和 {len(audit.fixes)} 个修复项')
    if not doc.units: raise ValueError('请先确认图纸单位')
    spaces={layout.name.casefold():Counter(_key(e) for e in layout
            if not (e.dxftype()=='VIEWPORT' and e.dxf.id==1)) for layout in doc.layouts}
    if not any(spaces.values()): raise ValueError('图纸为空')
    blocks={}
    for block in doc.blocks:
        name=block.name.casefold()
        if name.startswith(('*model_space','*paper_space')): continue
        blocks[name]=(_vec(block.block.dxf.base_point),Counter(_key(e) for e in block))
    layers={l.dxf.name.casefold():(l.dxf.color,l.dxf.lineweight,l.dxf.linetype.casefold(),l.is_frozen(),l.is_locked(),l.dxf.plot)
            for l in doc.layers}
    faces={}
    for e in doc.query("TEXT MTEXT"):
        name=e.dxf.style.casefold()
        if name in faces: continue
        style=doc.styles.get(e.dxf.style)
        faces[name]=(style.dxf.font.casefold(),style.dxf.bigfont.casefold(),style.get_extended_font_data())
    return doc.units,spaces,blocks,layers,faces,audit_links(doc)

def _compare(before,after):
    if before[5]!=after[5]:raise ValueError('DWG 关联对象或捕捉点发生变化')
    if before[0]!=after[0]: raise ValueError('图纸单位变化')
    if before[1].keys()!=after[1].keys(): raise ValueError('图纸布局变化')
    for space,old in before[1].items():
        new=after[1][space]
        if new!=old:
            changed=sorted({key[0] for key in (old-new)+(new-old)})
            raise ValueError(f'{space} 回读差异 {", ".join(changed)}，未交付 DWG')

    for index,kind in ((2,'图块'),(3,'图层'),(4,'文字样式或字体')):
        for name,values in before[index].items():
            if values!=after[index].get(name):
                raise ValueError(f'{kind}回读差异 {name}，未交付 DWG')

def _header(path,version):
    with path.open('rb') as fp: data=fp.read(256)
    if len(data)<256 or data[:6]!=VERSIONS[version].encode('ascii') or data[6:11]!=bytes(5):
        raise ValueError(f'DWG 文件头错误或版本不符，要求 {version}')

def _publish(dst,content):
    with dst.open('xb') as fp:
        try:
            fp.write(content)
            fp.flush()
        except OSError:
            fp.close()
            dst.unlink(missing_ok=True)
            raise
    return dst

def read_dwg(path,output=None,backend='auto'):
    # Decode into a fresh editable DXF. Never overwrite earlier files.
    source=Path(path).absolute()
    if source.suffix.lower()!='.dwg' or not source.is_file(): raise ValueError('请指定已有 DWG')
    dst=Path(output).absolute() if output else source.with_suffix('.read.dxf')
    if dst.suffix.lower()!='.dxf': raise ValueError('回读目标必须为新的 DXF')
    if dst.exists() or dst.is_symlink(): raise FileExistsError(f'保留原文件，请换路径 {dst}')
    data=source.read_bytes()
    version=next((key for key,x in VERSIONS.items() if data.startswith(x.encode('ascii'))),None)
    if not version: raise ValueError('仅支持 R2010、R2013、R2018 系列 DWG')
    _header(source,version)
    failures=[]
    dst.parent.mkdir(parents=True,exist_ok=True)
    for name,exe in _tools(backend).items():
        with tempfile.TemporaryDirectory(prefix='ping999-',dir=dst.parent) as temp:
            job=Path(temp).resolve()
            copy=job/'input'/'model.dwg'
            copy.parent.mkdir()
            copy.write_bytes(data)
            try:
                check=_convert(name,exe,copy,job/'result','DXF',version)
                inspect_dxf(check)
                content=check.read_bytes()
            except (ValueError,RuntimeError,OSError,subprocess.TimeoutExpired,ezdxf.DXFError) as err:
                failures.append(f'{name} {err}')
                continue
            if source.read_bytes()!=data: raise ValueError('原图已更新，请重新读取')
            return _publish(dst,content)
    raise RuntimeError('DWG 回读未通过。'+' | '.join(failures))

def export_dwg(path,version=None,backend='auto',*,learn=True):
    """Publish a same-stem DWG only after re-opening the new binary in a separate process."""
    source=Path(path).absolute()
    if version is None:
        if __package__: from .cad_memory import preferences
        else: from cad_memory import preferences
        version=preferences()['dwg_version']
    version=version.upper()
    if version not in VERSIONS: raise ValueError('可选版本 R2010、R2013、R2018')
    if source.suffix.lower()!='.dxf' or not source.is_file(): raise ValueError('请指定已有 DXF')
    dst=source.with_suffix('.dwg')
    if dst.exists() or dst.is_symlink(): raise FileExistsError(f'保留原文件，请更换版号 {dst}')
    tools=_tools(backend)
    raw=source.read_bytes()
    failures=[]
    for name,exe in tools.items():
        with tempfile.TemporaryDirectory(prefix='ping999-',dir=dst.parent) as temp:
            job=Path(temp).resolve()
            copy=job/'input'/'model.dxf'
            copy.parent.mkdir()
            copy.write_bytes(raw)
            before=inspect_dxf(copy)
            try:
                # Work only on the private conversion copy. Preserve anchors
                # and check ordinary drawing content before and after writing.
                expected=None
                if name=='acadts':
                    prepared=ezdxf.readfile(copy)
                    if sync_text_origins(prepared):
                        prepared.saveas(copy)
                        _compare(before,inspect_dxf(copy))
                    expected=_text_origins(prepared)
                binary=_convert(name,exe,copy,job/'output','DWG',version)
                _header(binary,version)
                content=binary.read_bytes()
                back=_convert(name,exe,binary,job/'check','DXF',version,verify=True)
                _compare(before,inspect_dxf(back))
                if expected is not None and expected!=_text_origins(ezdxf.readfile(back)):
                    raise ValueError('文字起笔位置回读不符，未交付 DWG')
                if content!=binary.read_bytes(): raise ValueError('回读过程中 DWG 发生变化')
            except (ValueError,RuntimeError,OSError,subprocess.TimeoutExpired,ezdxf.DXFError) as err:
                failures.append(f'{name} {err}')
                continue
            if raw!=source.read_bytes(): raise ValueError('原图已更新，重新核对后再导出')
            result=_publish(dst,content)
            if learn and name=='acadts':
                import sys
                try:
                    if __package__: from .cad_memory import learn_verified
                    else: from cad_memory import learn_verified
                    added=learn_verified(copy,version)
                    if added: print('新回归项已在本地验证，待保存 '+', '.join(added),file=sys.stderr)
                except Exception as exc:
                    print('DWG 已核对。新经验未写入，请单独复核 '+type(exc).__name__,file=sys.stderr)
            return result
    raise RuntimeError('DWG 未交付。'+' | '.join(failures))

if __name__=='__main__':
    ap=argparse.ArgumentParser(description='离线检查 DWG 转换器或转换并复核一张图')
    ap.add_argument('source',nargs='?',type=Path)
    ap.add_argument('--version',choices=VERSIONS)
    ap.add_argument('--backend',choices=['auto','acadts','acadsharp','oda'],default='auto')
    ap.add_argument('--out',type=Path,help='指定 DWG 读入时的新 DXF 路径')
    ap.add_argument('--no-learn',action='store_true')
    a=ap.parse_args()
    try:
        if not a.source: print(json.dumps(available(),default=str,ensure_ascii=False))
        elif a.source.suffix.lower()=='.dwg':
            if a.version: ap.error('读取 DWG 时自动识别版本')
            print(read_dwg(a.source,a.out,a.backend))
        elif a.out: ap.error('--out 仅供读取 DWG 使用')
        else: print(export_dwg(a.source,a.version,a.backend,learn=not a.no_learn))
    except (ValueError,RuntimeError,OSError,ezdxf.DXFError) as err:
        ap.exit(1,str(err)+'\n')
