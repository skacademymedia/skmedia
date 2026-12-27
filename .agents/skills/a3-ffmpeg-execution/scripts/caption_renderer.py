"""Generate V5.3-style ASS from the Skill 01 editorial decisions."""
from pathlib import Path
import re
import subprocess
from PIL import ImageFont

FAMILIES = ("Poppins SemiBold", "Poppins Bold", "Dancing Script SemiBold")
SIZE = dict(zip(FAMILIES, (150, 150, 128)))

def _norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())

def verify_fonts(font_files):
    """Reject substitutions by checking the font's internal face and style names."""
    result = {}
    for family in FAMILIES:
        if family not in font_files:
            raise ValueError("Missing font file: " + family)
        path = Path(font_files[family]).resolve(strict=True)
        face = ImageFont.truetype(str(path), SIZE[family])
        name, style = face.getname()
        acceptable = {_norm(family), _norm(family + " Regular")}
        if _norm(name) not in acceptable and _norm(name + style) not in acceptable:
            raise ValueError(f"Font substitution: expected {family}, got {name} {style}")
        result[family] = path
    return result

def fontconfig_files():
    """Resolve on Linux. Internal face verification also rejects fc-match fallback."""
    paths = {}
    patterns = {"Poppins SemiBold":"Poppins:style=SemiBold",
                "Poppins Bold":"Poppins:style=Bold",
                "Dancing Script SemiBold":"Dancing Script:style=SemiBold"}
    for family in FAMILIES:
        p = subprocess.run(["fc-match", "-f", "%{file}", patterns[family]],
                           capture_output=True, text=True, check=True)
        paths[family] = p.stdout.strip()
    return verify_fonts(paths)

def _time(cs):
    h, r = divmod(cs, 360000)
    m, r = divmod(r, 6000)
    s, c = divmod(r, 100)
    return f"{h}:{m:02d}:{s:02d}.{c:02d}"

def _safe_text(text):
    if any(c in text for c in "{}\\\r\n;"):
        raise ValueError("Caption contains unsafe ASS syntax or displayed semicolon")
    return text.split()

def _roles(cue, words):
    # Skill 01 supplies spans as exact words or phrases. Reject ambiguous matches.
    roles = [FAMILIES[0]] * len(words)
    for key, family in (("keyword_spans", FAMILIES[1]), ("script_spans", FAMILIES[2])):
        for span in cue[key]:
            tokens = _safe_text(span)
            matches = [i for i in range(len(words)-len(tokens)+1)
                       if words[i:i+len(tokens)] == tokens]
            if not tokens or len(matches) != 1:
                raise ValueError("Missing or ambiguous caption span: " + span)
            for i in range(matches[0], matches[0]+len(tokens)):
                if roles[i] != FAMILIES[0] and roles[i] != family:
                    raise ValueError("Overlapping caption roles")
                roles[i] = family
    return roles

def _width(words, roles, fonts):
    return 15*max(0,len(words)-1) + sum(fonts[r].getlength(w)
               for i, (w,r) in enumerate(zip(words,roles)))

def _height(roles, fonts):
    # PIL extents are a layout estimate. Final libass fit requires visual qualification.
    return max(fonts[r].getbbox("Ag")[3] - fonts[r].getbbox("Ag")[1] for r in set(roles))

def _split(words, roles, fonts, max_width):
    if len(words)==1 and _width(words, roles, fonts) <= max_width:
        return len(words)
    if _width(words, roles, fonts) <= max_width and FAMILIES[2] not in roles:
        return len(words)
    choices = []
    for i in range(1,len(words)):
        a = _width(words[:i],roles[:i],fonts)
        b = _width(words[i:],roles[i:],fonts)
        if max(a,b) <= max_width:
            choices.append((abs(a-b), i))
    if not choices:
        raise ValueError("Caption exceeds two-line width at approved font size")
    return min(choices)[1]

def _durations(words, total):
    if total < len(words):
        raise ValueError("Cue too short for word highlights")
    weights = [max(1,len(re.sub(r"\W","",w))) for w in words]
    rest = total-len(words)
    exact = [rest*w/sum(weights) for w in weights]
    out = [1+int(x) for x in exact]
    for i in sorted(range(len(out)),key=lambda i:exact[i]-int(exact[i]),reverse=True)[:total-sum(out)]:
        out[i] += 1
    return out

def _accepted_durations(words, entries, total, cid):
    """Preserve supplied karaoke durations, including any trailing cue hold."""
    if not isinstance(entries, (list, tuple)) or len(entries) != len(words):
        raise ValueError("Word timing count mismatch: " + cid)
    durations = []
    for word, entry in zip(words, entries):
        if not isinstance(entry, dict) or entry.get("word", "").replace(";", ",") != word:
            raise ValueError("Word timing token mismatch: " + cid)
        d = entry.get("duration_cs")
        if type(d) is not int or d <= 0:
            raise ValueError("Word duration must be a positive integer: " + cid)
        durations.append(d)
    if sum(durations) > total:
        raise ValueError("Word durations exceed cue window: " + cid)
    return durations

def generate_ass(decision, cue_windows, font_files, contrast_by_cue=None, anchors_by_cue=None,
                 word_timing_by_cue=None, contrast_darkening=None):
    """Return ASS text. Times are seconds keyed by cue_id. Anchors may contain
    primary_y, secondary_y and split_after for independently qualified layouts.
    Contrast is an explicit set of cue IDs approved for a feathered underlay.
    Optional word_timing_by_cue maps each cue ID to ordered word/duration_cs
    entries. A short total leaves the original trailing hold. Without this
    mapping, karaoke durations are estimates and need editorial qualification.
    """
    paths = verify_fonts(font_files)
    fonts = {f:ImageFont.truetype(str(paths[f]),SIZE[f]) for f in FAMILIES}
    contrast = set(contrast_by_cue or ())
    if contrast_darkening is not None and (
        type(contrast_darkening) not in (int, float) or not 0 <= contrast_darkening <= 0.60
    ):
        raise ValueError("Contrast darkening must be between 0 and 0.60")
    anchors = anchors_by_cue or {}
    if decision["schema_version"] != "a3-editorial-decision/v1":
        raise ValueError("Unsupported editorial contract")
    if decision["review"]["status"] != "READY":
        raise ValueError("Editorial decision is not READY")
    head = (Path(__file__).resolve().parents[1] / "assets/caption-style-v1.ass").read_text(encoding="utf-8")
    lines = [head]
    previous_end = 0
    for cue in decision["typography"]:
        cid = cue["cue_id"]
        if cid not in cue_windows:
            raise ValueError("Missing timing for " + cid)
        start, end = (round(float(v)*100) for v in cue_windows[cid])
        if start < previous_end or end <= start:
            raise ValueError("Overlapping or invalid cue: " + cid)
        previous_end = end
        words = _safe_text(cue["text"])
        if not words:
            raise ValueError("Empty cue")
        roles = _roles(cue,words)
        a = anchors.get(cid,{})
        # Raw PIL advances differ from libass glyph bounds. 1790 is a conservative
        # reference-derived estimate, not proof of rendered fit. Verify output visually.
        split = a["split_after"] if "split_after" in a else _split(words,roles,fonts,1790)
        if not isinstance(split,int) or not 0 < split <= len(words):
            raise ValueError("Invalid line split")
        groups = [(0,split)] + ([(split,len(words))] if split<len(words) else [])
        if any(_width(words[l:r],roles[l:r],fonts)>1790 for l,r in groups):
            raise ValueError("Caption exceeds safe width")
        if len(groups)==2:
            h1,h2 = (_height(roles[l:r],fonts) for l,r in groups)
            ys = [a.get("primary_y",round(1229-(h2+16)/2)),
                  a.get("secondary_y",round(1229+(h1+16)/2))]
        else:
            ys = [1229]
        if word_timing_by_cue is None:
            durations = _durations(words,end-start)
        else:
            if cid not in word_timing_by_cue:
                raise ValueError("Missing word timing: " + cid)
            durations = _accepted_durations(words,word_timing_by_cue[cid],end-start,cid)
        if cid in contrast:
            color = (r"\1c&H000000&\alpha&H"+format(round(255*(1-contrast_darkening)),"02X")+r"&"
                     if contrast_darkening is not None else r"\alpha&HCF&")
            if contrast_darkening is None:
                drawing = (r"m -520 0 b -520 -99 -233 -180 0 -180 b 287 -180 520 -99 520 0 "
                           r"b 520 99 233 180 0 180 b -287 180 -520 99 -520 0 c")
            else:
                # ASS drawing bounds must be positive for a centered \an5 anchor.
                drawing = (r"m 0 180 b 0 81 233 0 520 0 b 807 0 1040 81 1040 180 "
                           r"b 1040 279 807 360 520 360 b 233 360 0 279 0 180 c")
            shape = (r"{\an5\pos(540,1229)\fad(80,80)\blur26\bord0\shad0"+color+r"\p1}"
                     + drawing + r"{\p0}")
            lines.append(f"Dialogue: 0,{_time(start)},{_time(end)},Default,,0,0,0,,{shape}\n")
        for line_index,(l,r) in enumerate(groups):
            line_start = start+sum(durations[:l])
            is_secondary = line_index == 1 and FAMILIES[2] in roles[l:r]
            if is_secondary:
                prefix = (r"{\an5\pos(540,"+str(ys[line_index])+r")\fad(150,80)"
                          r"\alpha&HFF&\t(0,180,\alpha&H00&)\fscx100\fscy100}")
            else:
                prefix = (r"{\an5\pos(540,"+str(ys[line_index])+r")\fad(80,80)"
                          r"\fscx95\fscy95\t(0,120,\fscx100\fscy100)}")
            text = []
            for i in range(l,r):
                family = roles[i]
                text.append(r"{\kf"+str(durations[i])+"}"+r"{\fn"+family+r"\fs"+str(SIZE[family])+"}"+
                            words[i]+r"{\fnPoppins SemiBold\fs150}")
            # Spaces must be outside override blocks to preserve spoken word boundaries.
            body = " ".join(text)
            layer = 2 if is_secondary else 1
            lines.append(f"Dialogue: {layer},{_time(line_start)},{_time(end)},Default,,30,30,0,,{prefix}{body}\n")
    return "".join(lines)

def write_ass(path, decision, cue_windows, font_files, **kwargs):
    Path(path).write_text(generate_ass(decision,cue_windows,font_files,**kwargs),encoding="utf-8")
