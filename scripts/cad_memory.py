"""Validated defaults and a finite, anonymous catalog of reproducible DWG checks."""
from pathlib import Path
import argparse
import json
import math
import os
import tempfile
import ezdxf

FILE=Path(__file__).resolve().parents[1]/'references'/'experience.json'
VERSIONS=('R2010','R2013','R2018')
PAPERS=('A4','A3','A2','A1','A0')
FEATURES=frozenset(('arc','block','bulge','chinese','diameter','dim-assoc','ellipse','rotated-text','spline','text-origin','vertical'))

def _validate(data):
    if not isinstance(data,dict) or set(data)!={'schema','dwg_version','paper','regressions'} or data['schema']!=1:
        raise ValueError('经验文件结构异常，不覆盖原记录')
    if data['dwg_version'] not in VERSIONS or data['paper'] not in PAPERS:
        raise ValueError('默认格式或纸张无效')
    rules=data['regressions']
    if not isinstance(rules,list) or not set(rules)<=FEATURES or rules!=sorted(set(rules)):
        raise ValueError('回归项无效')
    return data

def preferences():
    return _validate(json.loads(FILE.read_text(encoding='utf-8')))

def features(doc):
    # No filenames, values, free-form strings, client identifiers or geometry leave this function.
    flags=set()
    if len(doc.objects.query('DIMASSOC')):flags.add('dim-assoc')
    for layout in doc.layouts:
        for e in layout:
            t=e.dxftype()
            if t in ('ARC','ELLIPSE','SPLINE'): flags.add(t.lower())
            if t=='INSERT': flags.add('block')
            if t=='LWPOLYLINE' and e.has_arc: flags.add('bulge')
            if t in ('TEXT','MTEXT'):
                if any(0x3400<=ord(c)<=0x9fff for c in e.plain_text()): flags.add('chinese')
                if t=='TEXT' and e.dxf.halign in (1,2): flags.add('text-origin')
                if t=='TEXT' and e.dxf.rotation%360: flags.add('rotated-text')
            if t=='DIMENSION':
                if e.dimtype==3: flags.add('diameter')
                if e.dimtype==0 and math.isclose(e.dxf.angle%180,90,abs_tol=1e-6): flags.add('vertical')
    return flags

def exercise(rules,version):
    """Generate a synthetic order unrelated to any customer's text, paths and dimensions."""
    if __package__:
        from .cad_order import Drawing
        from .dwg_export import export_dwg,read_dwg,inspect_dxf,_compare
    else:
        from cad_order import Drawing
        from dwg_export import export_dwg,read_dwg,inspect_dxf,_compare
    with tempfile.TemporaryDirectory(prefix='ping999-check-') as tmp:
        d=Drawing(scale=1)
        d.rect(0,0,186,92)
        d.dim((0,0),(186,0),-10)
        expected=[186]
        if 'vertical' in rules:
            d.dim((0,0),(0,92),-12,'y')
            expected.append(92)
        if 'diameter' in rules:
            d.dia(d.circle((42,48),24),(61,67))
            expected.append(24)
        if 'chinese' in rules: d.label((94,79),'定位孔 甲乙')
        if 'rotated-text' in rules: d.label((175,58),'AB',rotation=90)
        if 'text-origin' in rules:
            from ezdxf.enums import TextEntityAlignment
            d.label((161,73),'R-208').set_placement((161,73),align=TextEntityAlignment.MIDDLE_RIGHT)
            d.label((68,28),'C-314')
        if 'block' in rules:
            item=d.doc.blocks.new('PIN')
            item.add_circle((0,0),2)
            item.add_line((-3,0),(3,0))
            for x in (15,150):d.m.add_blockref('PIN',(x,12))
        if 'bulge' in rules:
            d.m.add_lwpolyline([(76,32,0),(98,32,1),(98,44,0),(76,44,1)],format='xyb',close=True)
        if 'arc' in rules:d.m.add_arc((125,46),15,28,162)
        if 'ellipse' in rules:d.m.add_ellipse((135,24),(9,0),0.65)
        if 'spline' in rules:d.m.add_spline([(20,15),(32,23),(38,19),(43,21)])
        src=d.save(Path(tmp)/'example.dxf')
        dwg=export_dwg(src,version,'acadts',learn=False)
        result=read_dwg(dwg,backend='acadts')
        _compare(inspect_dxf(src),inspect_dxf(result))
        doc=ezdxf.readfile(result)
        if 'dim-assoc' in rules:
            if __package__: from .dim_assoc import audit_links,resolved_values
            else: from dim_assoc import audit_links,resolved_values
            if len(audit_links(doc,require_all=True))!=len(expected):raise ValueError('标注关联数量异常')
            probe=ezdxf.readfile(result)
            wire=probe.modelspace().query('LWPOLYLINE')[0]
            wire[1]=(191,0)
            first=probe.modelspace().query('DIMENSION')[0]
            if not math.isclose(resolved_values(probe)[first.dxf.handle],191):raise ValueError('移动端点未重算')
        if not set(rules)<=features(doc): raise ValueError('测试未覆盖目标特征')
        values=[e.get_measurement() for e in doc.modelspace().query('DIMENSION')]
        if len(values)!=len(expected) or any(abs(v-w)>1e-6 for v,w in zip(values,expected)):
            raise ValueError('独立尺寸检查失败')
        if 'chinese' in rules:
            labels=[e for e in doc.modelspace().query('TEXT') if e.plain_text()=='定位孔 甲乙']
            if len(labels)!=1: raise ValueError('中文回读失败')
            style=doc.styles.get(labels[0].dxf.style)
            if style.dxf.font.casefold()!='msyh.ttc' or style.get_extended_font_data()[0]!='Microsoft YaHei':
                raise ValueError('中文默认字体回读失败')
        if 'text-origin' in rules:
            labels={e.dxf.text:e.dxf for e in doc.modelspace().query('TEXT')}
            for text,x,y,alignment in [('R-208',161,73,2),('C-314',68,28,1)]:
                t=labels[text]
                if t.halign!=alignment or t.valign!=2 or not t.align_point.isclose((x,y,0)):
                    raise ValueError('文字对齐点或对齐方式改变')
                if not x-23<t.insert.x<x-2 or not math.isclose(t.insert.y,y-t.height/2,abs_tol=1e-6):
                    raise ValueError('右对齐或居中文字错误地从对齐点起笔')
            if 'rotated-text' in rules:
                t=labels['AB']
                if not t.insert.y<58 or not math.isclose(t.insert.x,175+t.height/2,abs_tol=1e-6):
                    raise ValueError('旋转文字起笔方向错误')
        for dim in doc.modelspace().query('DIMENSION'):
            if dim.dimtype!=0: continue
            labels=list(dim.get_geometry_block().query('MTEXT'))
            angle=math.radians(dim.dxf.angle)
            if len(labels)!=1 or math.dist(labels[0].get_text_direction(),(math.cos(angle),math.sin(angle),0))>1e-6:
                raise ValueError('线性尺寸文字方向错误')

def _persist(old,updated):
    _validate(updated)
    if old==updated: return False
    if FILE.is_symlink(): raise ValueError('拒绝覆盖链接')
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=FILE.parent,delete=False) as fp:
        temp=Path(fp.name)
        json.dump(updated,fp,ensure_ascii=False,indent=2)
        fp.write('\n')
    try:
        if old!=preferences(): raise RuntimeError('经验已更新，请基于最新版本重试')
        os.replace(temp,FILE)
    finally:
        temp.unlink(missing_ok=True)
    return True

def learn_verified(source,version):
    """Only after successful export. Retain just new feature names that pass a fresh synthetic test."""
    old=preferences()
    new=features(ezdxf.readfile(source))-set(old['regressions'])
    if not new:return []
    rules=sorted(set(old['regressions'])|new)
    for v in dict.fromkeys([version,old['dwg_version']]):
        exercise(rules,v)
    _persist(old,dict(old,regressions=rules))
    return sorted(new)

def main():
    ap=argparse.ArgumentParser(description='查看已验证的经验，复测或按用户的长期要求修改偏好')
    ap.add_argument('--verify',action='store_true')
    ap.add_argument('--all-versions',action='store_true')
    ap.add_argument('--set-version',choices=VERSIONS)
    ap.add_argument('--set-paper',choices=PAPERS)
    args=ap.parse_args()
    old=preferences()
    current=dict(old)
    if args.set_version:current['dwg_version']=args.set_version
    if args.set_paper:current['paper']=args.set_paper
    if args.verify or args.all_versions or old!=current:
        for v in (VERSIONS if args.all_versions else [current['dwg_version']]):
            exercise(current['regressions'],v)
            print(v,'PASS')
    _persist(old,current)
    print(json.dumps(current,ensure_ascii=False))

if __name__=='__main__': main()
