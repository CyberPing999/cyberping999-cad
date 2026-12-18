"""Local helpers for real-size, editable, millimetre drawings. No network or application state."""
from collections import Counter
from pathlib import Path
import argparse
import hashlib
import json
import math
import ezdxf
from ezdxf.enums import TextEntityAlignment
from ezdxf.fonts import fonts

if __package__:
    from .dim_assoc import associate, audit_links, resolved_values
    from .dwg_native import inspect_native, edit_native
    from .cad_memory import preferences
    from .text_position import sync_text_origins,metric_face
else:
    from dim_assoc import associate, audit_links, resolved_values
    from dwg_native import inspect_native, edit_native
    from cad_memory import preferences
    from text_position import sync_text_origins,metric_face

SHEETS = {"A4":(297,210),"A3":(420,297),"A2":(594,420),"A1":(841,594),"A0":(1189,841)}
SCALES = (.1,.2,.5,1,2,2.5,5,10,15,20,25,30,40,50,75,100,125,150,200,250,500,1000)

def positive(value):
    value=float(value)
    if not math.isfinite(value) or value<=0:
        raise ValueError("长度或比例必须为有限正数")
    return value

def pick_scale(w,h,paper=None,portrait=False,allowance=30):
    """Return model mm per paper mm, reserving extra paper mm on each side for dimensions."""
    if paper is None: paper=preferences()['paper']
    a,b=SHEETS[paper]
    if portrait: a,b=b,a
    for n in SCALES:
        if n>=1 and w/n+2*allowance<=a-24 and h/n+2*allowance<=b-24:
            return n
    raise ValueError("请增大图幅或指定更小的出图比例")

def spare(path):
    path=Path(path)
    if path.exists(): raise FileExistsError(f"保留现有文件，请换版号 {path}")
    path.parent.mkdir(parents=True,exist_ok=True)
    return path

def read_checked(path):
    doc=ezdxf.readfile(path)
    result=doc.audit()
    if result.errors or result.fixes:
        raise ValueError(f"DXF 审计发现 {len(result.errors)} 个错误、{len(result.fixes)} 个修复项，原文件未写回")
    return doc

def describe(path):
    doc=read_checked(path)
    m=doc.modelspace()
    dims=[]
    for e in m.query("DIMENSION"):
        typ=e.dimtype
        val=e.get_measurement() if typ in (0,1,3,4) else None
        fmt=e.dxf.get('text','<>') or '<>'
        dims.append(dict(handle=e.dxf.handle,kind=typ,value=val,format=fmt,
                         literal='<>' not in fmt,block=e.dxf.get("geometry","")))
    return dict(file=Path(path).name,sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(),
                dxf=doc.dxfversion,unit_code=doc.units,layouts=doc.layout_names(),
                types=dict(Counter(e.dxftype() for e in m)),
                layers=dict(Counter(e.dxf.layer for e in m)),dimensions=dims)

class Drawing:
    """Conveniences for new drawings. Use .m and .doc for the full ezdxf API."""
    def __init__(self,scale=1,font=None,decimals=2):
        self.targets={}
        self.scale=positive(scale)
        self.doc=d=ezdxf.new('R2010',setup=True,units=4)
        self.m=d.modelspace()
        d.header["$MEASUREMENT"]=1
        d.header["$LTSCALE"]=self.scale
        for name,color,weight,lt in [
            ("OUTLINE",7,35,"Continuous"),("DETAIL",3,25,"Continuous"),
            ("AXIS",1,13,"CENTER"),("DIMS",4,18,"Continuous"),("NOTES",2,18,"Continuous")]:
            d.layers.add(name,color=color,lineweight=weight,linetype=lt)
        # The delivery machine, not this renderer, resolves the fonts in CAD.
        self.windows_default=font is None
        self.cjk='msyh.ttc' if self.windows_default else font
        style=d.styles.add("ORDER_TEXT",font=self.cjk)
        if self.cjk.casefold()=='msyh.ttc':
            style.set_extended_font_data('Microsoft YaHei')
        d.dimstyles.new('ORDER_MM',dxfattribs=dict(dimscale=self.scale,dimlfac=1.0,
            dimtxt=2.65,dimtxsty='ORDER_TEXT',dimasz=2.0,dimexe=1.6,dimexo=.9,
            dimtad=1,dimgap=.85,dimdec=int(decimals),dimzin=8,dimdsep=46,
            dimtih=0,dimtoh=1,dimcen=0,dimtmove=1,dimblk=''))
    def line(self,a,b,layer="OUTLINE"):
        if math.dist(a,b)<1e-9: raise ValueError('零长线段')
        return self.m.add_line(a,b,dxfattribs={'layer':layer})
    def poly(self,points,closed=True,layer="OUTLINE"):
        pts=list(points)
        if closed and pts[0]==pts[-1]: pts.pop()
        if len(pts)<(3 if closed else 2): raise ValueError('轮廓缺少顶点')
        return self.m.add_lwpolyline(pts,close=closed,dxfattribs={'layer':layer})
    def rect(self,x,y,w,h,layer="OUTLINE"):
        positive(w);positive(h)
        return self.poly([(x,y),(x+w,y),(x+w,y+h),(x,y+h)],layer=layer)
    def circle(self,center,diameter,layer="OUTLINE"):
        return self.m.add_circle(center,positive(diameter)/2,dxfattribs={'layer':layer})
    def label(self,at,text,height=3,layer="NOTES",rotation=0):
        return self.m.add_text(text,height=positive(height)*self.scale,
               dxfattribs=dict(style='ORDER_TEXT',layer=layer,rotation=rotation)).set_placement(
                   at,align=TextEntityAlignment.MIDDLE_CENTER)
    def _finish(self,dim,expected):
        dim.render()
        e=dim.dimension
        value=e.get_measurement()
        if not math.isclose(value,expected,abs_tol=1e-7): raise ValueError("标注测值错误")
        e.dxf.actual_measurement=value
        return e
    def dim(self,a,b,at,axis='x'):
        if axis not in ('x','y'): raise ValueError('axis 取 x 或 y')
        i=int(axis=='y')
        gap=positive(abs(a[i]-b[i]))
        if a[i]>b[i]: a,b=b,a
        base=(a[0],at) if i==0 else (at,a[1])
        dim=self.m.add_linear_dim(base=base,p1=a,p2=b,angle=90*i,dimstyle="ORDER_MM",
                                  dxfattribs={'layer':'DIMS'})
        return self._finish(dim,gap)
    def dia(self,circle,label_at,count=1):
        if circle.dxftype()!='CIRCLE' or not isinstance(count,int) or count<1:
            raise ValueError("请传入图内的圆及实际正整数数量")
        dim=self.m.add_diameter_dim(center=circle.dxf.center,radius=circle.dxf.radius,
              location=label_at,text='<>' if count==1 else f'{count}×<>',
              dimstyle="ORDER_MM",dxfattribs={'layer':'DIMS'})
        return self.bind(self._finish(dim,2*circle.dxf.radius),circle)
    def slot_mark(self,center,radius,angle=0):
        """Show the arc center and straight-side tangent station of a round-ended slot."""
        from ezdxf.math import Vec2
        p=Vec2(center)
        r=positive(radius)
        u=Vec2.from_deg_angle(angle)
        marks=[]
        for direction,size in ((u,0.65*r),(u.orthogonal(),r+min(r*.35,1.5*self.scale))):
            e=self.line(p-size*direction,p+size*direction,'AXIS')
            e.dxf.linetype='Continuous'
            marks.append(e)
        return marks
    def radius_pair(self,inner,outer,*,directions=(-55,225),offset=None):
        """Place two concentric callouts into separate free sectors. Angles are degrees."""
        from ezdxf.math import Vec3
        if not (inner.dxftype()==outer.dxftype()=='CIRCLE' and
                inner.dxf.center.isclose(outer.dxf.center) and inner.dxf.radius<outer.dxf.radius):
            raise ValueError('内外圆必须同心且半径递增')
        a,b=directions
        if abs((a-b+180)%360-180)<75:raise ValueError('两条引线夹角过小')
        pad=positive(offset if offset is not None else 11*self.scale)
        dims=[]
        for circle,angle in zip((inner,outer),(a,b)):
            c=circle.dxf.center
            pt=c+Vec3.from_deg_angle(angle,outer.dxf.radius+pad)
            dm=self.m.add_radius_dim(center=c,radius=circle.dxf.radius,location=pt,
                 dimstyle='ORDER_MM',dxfattribs={'layer':'DIMS'})
            dims.append(self.bind(self._finish(dm,circle.dxf.radius),circle))
        return tuple(dims)
    def bind(self,dimension,*targets):
        if dimension.doc is not self.doc: raise ValueError('标注不在本图')
        self.targets[dimension.dxf.handle]=targets
        return dimension
    def save(self,path,check=None,*,require_all=False):
        """Save DXF, reopen, audit, then run the order-specific check(modelspace)."""
        from ezdxf import zoom
        path=spare(path)
        if path.suffix.lower()!='.dxf': raise ValueError("请使用 .dxf")
        if self.windows_default:
            # Normalize local preview faces on newly drawn sheets only.
            for style in self.doc.styles:
                if style.dxf.font.casefold() in ('notosanscjk-regular.ttc','notosanscjk-bold.ttc'):
                    bold='bold' in style.dxf.font.casefold()
                    style.dxf.font='msyhbd.ttc' if bold else 'msyh.ttc'
                    # The bold TTC selects the weight. A redundant bold flag loses the family in the DWG writer.
                    style.set_extended_font_data('Microsoft YaHei')
        skipped=associate(self.doc,self.targets,require_all=require_all)
        if skipped:
            import sys
            print(f'未能安全关联的标注 {skipped}',file=sys.stderr)
        links=audit_links(self.doc,require_all=require_all)
        sync_text_origins(self.doc)
        zoom.extents(self.m,factor=1.10)
        with path.open('xt',encoding='utf-8') as fp: self.doc.write(fp)
        d=read_checked(path)
        if d.units!=4: raise ValueError('DXF 不是毫米图')
        for e in d.modelspace().query('DIMENSION'):
            if e.dimtype in (0,1,3,4):
                v=e.get_measurement()
                if not math.isfinite(v) or not math.isclose(v,e.dxf.get('actual_measurement',v),abs_tol=1e-6):
                    raise ValueError('尺寸缓存与几何不一致')
                if not e.get_geometry_block(): raise ValueError('缺少尺寸图块')
        if links!=audit_links(d,require_all=require_all):raise ValueError('标注关联保存不一致')
        if check is not None: check(d.modelspace())
        return path

def plot(path,scale,paper=None,portrait=False,margin=12,png=True):
    """Plot model space only. A scale of 50 means 1:50. Reject clipping, never silently fit."""
    if paper is None: paper=preferences()['paper']
    import pymupdf as fitz
    from ezdxf.addons.drawing import Frontend, RenderContext, layout, config, pymupdf
    scale=positive(scale)
    margin=positive(margin)
    source=Path(path)
    out=spare(source.with_suffix('.pdf'))
    if png: preview=spare(source.with_suffix('.png'))
    doc=read_checked(source)
    if doc.units!=4: raise ValueError("仅支持明确以毫米为单位的模型。保留原图并核对单位")
    # This document is in memory only. Never write a preview fallback to a CAD file.
    for style in doc.styles:
        face=style.dxf.font.casefold()
        if face not in ('msyh.ttc','msyhbd.ttc') or fonts.font_manager.has_font(face):
            continue
        other=metric_face(face)
        if other:
            style.dxf.font=other
            style.discard_xdata('ACAD')
        elif any(e.dxf.style.casefold()==style.dxf.name.casefold() and not e.plain_text().isascii()
                 for e in doc.query('TEXT MTEXT')):
            raise ValueError('缺少用于预览的中文字体，请核对图纸字体')
    ctx=RenderContext(doc)
    backend=pymupdf.PyMuPdfBackend()
    cfg=config.Configuration(background_policy=config.BackgroundPolicy.WHITE,
                             color_policy=config.ColorPolicy.BLACK,
                             max_flattening_distance=min(.05*scale,.5))
    Frontend(ctx,backend,config=cfg).draw_layout(doc.modelspace())
    box=backend.player().bbox()
    if not box.has_data or box.size.x<=0 or box.size.y<=0: raise ValueError('模型空间为空或范围退化')
    w,h=SHEETS[paper]
    if portrait: w,h=h,w
    if box.size.x/scale>w-2*margin or box.size.y/scale>h-2*margin:
        raise ValueError(f"连标注约需 {box.size.x/scale:.1f} × {box.size.y/scale:.1f} mm，超出图幅。调整排布或比例后再出图")
    page=layout.Page(w,h,margins=layout.Margins.all(margin))
    # Compensate for truncation to integer PostScript points in ezdxf's PDF coordinate space.
    pts=max(w,h)*72/25.4
    units=getattr(pymupdf,'get_coordinate_output_space',lambda page: pts)(page)
    pdf=backend.get_pdf_bytes(page,settings=layout.Settings(fit_page=False,scale=pts/units/scale))
    with fitz.open(stream=pdf,filetype='pdf') as f:
        p=f[0]
        if len(f)!=1 or max(abs(p.rect.width*25.4/72-w),abs(p.rect.height*25.4/72-h))>.5:
            raise ValueError('PDF 图幅异常')
        if not p.get_drawings(): raise ValueError('PDF 没有矢量图形')
        p.set_mediabox(fitz.Rect(0,0,w*72/25.4,h*72/25.4))
        pdf=f.tobytes(garbage=3,deflate=True)
        if png: image=p.get_pixmap(dpi=125,alpha=False).tobytes("png")
    with out.open('xb') as fp: fp.write(pdf)
    if png:
        with preview.open('xb') as fp: fp.write(image)
    return out

def read_dwg(path,output=None,backend='auto'):
    if __package__: from .dwg_export import read_dwg as decode
    else: from dwg_export import read_dwg as decode
    return decode(path,output,backend)

def export_dwg(path,version=None,backend="auto",*,learn=True):
    if __package__:
        from .dwg_export import export_dwg as convert
    else:
        from dwg_export import export_dwg as convert
    return convert(path,version,backend,learn=learn)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description='Read a local DXF. Optionally plot millimetre model space.')
    parser.add_argument('source',type=Path)
    parser.add_argument('--plot',type=float,metavar='DENOMINATOR')
    parser.add_argument('--paper',choices=tuple(SHEETS),default=None)
    parser.add_argument('--portrait',action='store_true')
    parser.add_argument('--dwg',nargs='?',const=preferences()['dwg_version'],choices=['R2010','R2013','R2018'])
    parser.add_argument('--no-learn',action='store_true')
    opts=parser.parse_args()
    print(json.dumps(describe(opts.source),ensure_ascii=False,indent=2))
    if opts.plot is not None: print(plot(opts.source,opts.plot,opts.paper,opts.portrait))
    if opts.dwg:
        try: print(export_dwg(opts.source,opts.dwg,learn=not opts.no_learn))
        except (RuntimeError,ValueError,OSError,ezdxf.DXFError) as exc: parser.exit(1,str(exc)+'\n')
