"""Keep native TEXT alignment and its cached baseline consistent for initial DWG display."""
import math
from functools import lru_cache

from ezdxf.fonts import fonts
from ezdxf.math import Vec3

def metric_face(name):
    """Use local metrics only. The receiver's font reference must stay unchanged."""
    if fonts.font_manager.has_font(name): return name
    key=name.casefold()
    if key in ('msyh.ttc','msyhbd.ttc','simhei.ttf','simsun.ttc'):
        choices=(['NotoSansCJK-Bold.ttc'] if key=='msyhbd.ttc' else []) + [
            'NotoSansCJK-Regular.ttc','SourceHanSansSC-Regular.otf','simhei.ttf','simsun.ttc','PingFang.ttc']
    elif key=='arial.ttf':
        choices=['LiberationSans-Regular.ttf','Arimo-Regular.ttf']
    else:
        return None
    return next((f for f in choices if fonts.font_manager.has_font(f)),None)

def sync_text_origins(doc):
    """Fill coincident insertion/justification points on simple planar TEXT only.

    Keep valid independent coordinates. FIT/ALIGNED have a different two-point
    definition. Never move their endpoints or change the editable anchor.
    """
    @lru_cache(maxsize=128)
    def metric(name):
        face=metric_face(name)
        return fonts.make_font(face,1) if face else None

    count=0
    for e in doc.query('TEXT'):
        d=e.dxf
        ha,va=d.halign,d.valign
        if (not (ha or va) or ha not in (0,1,2) or va not in (0,1,2,3)
                or not d.hasattr('align_point') or d.text_generation_flag or d.oblique
                or d.width<=0 or d.height<=0 or tuple(d.extrusion)!=(0.,0.,1.)
                or not d.insert.isclose(d.align_point,rel_tol=0,abs_tol=1e-9)):
            continue
        style=doc.styles.get(d.style).dxf
        if style.flags & 4 or style.bigfont: continue
        line=e.plain_text()
        if not line.strip() or '%<' in line: continue
        font=metric(style.font)
        if font is None: continue
        w=font.text_width(line)*d.width*d.height
        dy=(0,font.measurements.descender_height,-.5,-1)[va]*d.height
        offset=Vec3(-w*ha/2,dy,0).rotate_deg(d.rotation)
        if not all(map(math.isfinite,offset)): raise ValueError('文字定位值无效')
        d.insert=d.align_point+offset
        count+=1
    return count
