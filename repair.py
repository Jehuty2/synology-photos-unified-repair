#!/usr/bin/env python3
"""Experimental one-shot shared-space Synology Photos repair; no daemon."""
import argparse, collections, concurrent.futures, datetime, fcntl, hashlib
import json, math, os, re, secrets, shutil, subprocess, sys, tempfile, time
from pathlib import Path, PurePosixPath
from fractions import Fraction

os.environ["PATH"] = "/usr/local/bin:/var/packages/ffmpeg7/target/bin:/var/packages/imagemagick/target/bin:/usr/syno/bin:/usr/syno/sbin:/usr/bin:/usr/sbin:/bin:/sbin"
os.environ["MAGICK_THREAD_LIMIT"] = "1"
os.umask(0o077)
PHOTO=Path("/volume1/photo")
ROOT=Path("/volume1/@photos-preview-repair")
GOOD=None
FILM="SYNOPHOTO_FILM_H.mp4"
INDEX="SYNOINDEX_MEDIA_INFO"
THUMBS=["SYNOPHOTO_THUMB_"+s+".jpg" for s in ("SM","M","XL")]
FF=shutil.which("ffmpeg7") or shutil.which("ffmpeg")
FP=shutil.which("ffprobe7") or shutil.which("ffprobe")
MAG=shutil.which("magick") or shutil.which("convert")
EXIF=shutil.which("exiftool")
PSQL=shutil.which("psql")
DUMP=shutil.which("pg_dump")
GPU="/dev/dri/renderD128"
GIB=1024**3
VERSION="1.9.1-10928"
START=time.time()
RUN=None
TEMPLATE=None
REF_SPANS=None

class Skip(Exception): pass
class Fatal(Exception): pass
def need(c,msg):
    if not c: raise Skip(msg)
def log(s):
    print(datetime.datetime.now().strftime("%H:%M:%S"),s,flush=True)
def run(args, *, text=True, timeout=120):
    result=subprocess.run([str(a) for a in args],stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          universal_newlines=text,timeout=timeout)
    if result.returncode:
        err=result.stderr if text else result.stderr.decode(errors="replace")
        raise Skip("command failed: "+str(args[0])+" "+err[-900:])
    return result.stdout
def db(sql):
    r=subprocess.run(["sudo","-u","postgres",PSQL,"-X","-qAt","-v","ON_ERROR_STOP=1","-d","synofoto"],
        input=sql,stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=60)
    if r.returncode: raise Fatal("PostgreSQL: "+r.stderr[-1500:])
    return r.stdout.strip()
def lit(s):
    return "'"+str(s).replace("'","''")+"'"
def js(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(",",":"),allow_nan=False)
def save(path,obj):
    tmp=path.with_name(path.name+".tmp")
    with tmp.open("w",encoding="utf-8") as f:
        json.dump(obj,f,ensure_ascii=False,indent=2)
        f.flush();os.fsync(f.fileno())
    os.replace(str(tmp),str(path))
def digest(path,alg="sha256"):
    h=hashlib.new(alg)
    with path.open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""): h.update(b)
    return h.hexdigest()
def probe(path):
    return json.loads(run([FP,"-v","error","-show_streams","-show_format","-of","json",path],timeout=60))
def video_stream(p):
    return next((s for s in p["streams"] if s.get("codec_type")=="video" and not s.get("disposition",{}).get("attached_pic")),None)
def jpeg(path):
    if not path.is_file() or path.is_symlink() or not path.stat().st_size: return False
    try:
        s=video_stream(probe(path))
        return s and s["codec_name"]=="mjpeg" and s["width"]>0 and s["height"]>0
    except Exception: return False
def disk_ok(extra=0):
    d=shutil.disk_usage(str(PHOTO))
    return d.free-extra>max(100*GIB,int(d.total*.05))
def source_path(rel):
    p=PurePosixPath(rel)
    need(p.is_absolute() and ".." not in p.parts,"invalid DB path")
    src=PHOTO.joinpath(*p.parts[1:])
    need(src.is_file() and not src.is_symlink(),"original missing or symlink")
    need(src.resolve()==PHOTO.resolve().joinpath(*p.parts[1:]),"symlink/redirect in original path")
    return src
def safe_side(src):
    side=src.parent/"@eaDir"/src.name
    for p in (side.parent,side):
        need(not p.is_symlink() and (not p.exists() or p.is_dir()),"invalid sidecar path")
    return side
def identity(p):
    s=p.stat();return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)
def snapshot_expr(uid):
    uid=int(uid)
    return """(SELECT jsonb_build_object(
       'unit',(SELECT to_jsonb(u) FROM unit u WHERE id={i}),
       'path',(SELECT f.name || '/' || u.filename FROM unit u JOIN folder f ON f.id=u.id_folder WHERE u.id={i}),
       'thumbnail',(SELECT jsonb_agg(to_jsonb(t) ORDER BY type) FROM thumbnail t WHERE id_unit={i}),
       'version',(SELECT jsonb_agg(to_jsonb(t)) FROM thumbnail_version t WHERE id_unit={i}),
       'convert',(SELECT jsonb_agg(to_jsonb(t) ORDER BY quality) FROM video_convert t WHERE id_unit={i})))""".format(i=uid)
def snapshot(uid):
    return json.loads(db("SELECT "+snapshot_expr(uid)+";"))
def candidates():
    sql="""SELECT u.id,u.type FROM unit u JOIN folder f ON f.id=u.id_folder
       WHERE u.id_user=0 AND f.id_user=0 AND u.type IN (0,1)
       AND EXISTS (SELECT 1 FROM thumbnail t WHERE t.id_unit=u.id AND
         ((t.type IN (0,1,3) AND t.status=2) OR (u.type=1 AND t.type=6 AND t.status=3)))
       AND NOT EXISTS (SELECT 1 FROM thumbnail t WHERE t.id_unit=u.id AND t.status IN (101,102))
       ORDER BY CASE WHEN lower(u.filename) LIKE '%.dng' THEN 2 WHEN lower(u.filename) LIKE '%.heic' OR lower(u.filename) LIKE '%.heif' THEN 0 ELSE 1 END, u.id;"""
    return [(int(a),int(b)) for a,b in (l.split("|") for l in db(sql).splitlines() if l)]
def ratio(s, fallback=30.0):
    try:
        x=float(Fraction(s))
        return x if math.isfinite(x) and x>0 else fallback
    except (ValueError,ZeroDivisionError,TypeError): return fallback
def dims(w,h,long=1024):
    k=min(1,long/max(w,h))
    return max(2,int(w*k)//2*2),max(2,int(h*k)//2*2)
def orientation(v):
    rot=0
    for sd in v.get("side_data_list",[]):
        if "rotation" in sd: rot=float(sd["rotation"])
    if not rot: rot=float(v.get("tags",{}).get("rotate",0) or 0)
    need(abs(rot-round(rot/90)*90)<.5,"unsupported rotation")
    return int(round(rot/90)*90)%360
def hdr_filter(v):
    tr=v.get("color_transfer","")
    if tr in ("smpte2084","arib-std-b67"):
        return "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=limited"
    need(not (v.get("color_primaries")=="bt2020" and tr in ("","unknown","unspecified")),"uncertain HDR metadata")
    return ""
def ffbase():
    return [FF,"-v","error","-nostdin","-threads","2","-filter_threads","1"]
def encode(src,p,v,stage):
    dur=float(p["format"].get("duration",0))
    need(0<dur<172800,"invalid or >48h duration")
    need(disk_ok(int(dur*400000)+GIB),"disk reserve")
    rot=orientation(v);hdr=hdr_filter(v)
    w,h=int(v["width"]),int(v["height"])
    if rot in (90,270): w,h=h,w
    w,h=dims(w,h)
    fps=min(30,ratio(v.get("avg_frame_rate") or v.get("r_frame_rate")))
    common=["-map","0:"+str(v["index"]),"-map","0:a:0?","-sn","-dn",
           "-map_metadata","-1","-metadata:s:v:0","rotate=0","-c:v","h264_vaapi",
           "-b:v","2M","-maxrate","3M","-c:a","aac","-b:a","128k","-ac","2","-ar","44100",
           "-r",str(fps),"-movflags","+faststart"]
    timeout=max(180,int(dur*12+120))
    # Hardware decode and encode, as verified on this device. Rotated/HDR media
    # use bounded software filters before uploading to the same hardware encoder.
    if not hdr and not rot:
        cmd=ffbase()+["-hwaccel","vaapi","-hwaccel_device",GPU,
                       "-hwaccel_output_format","vaapi","-noautorotate","-i",src,
                       "-vf","scale_vaapi=w={}:h={}:format=nv12".format(w,h)]+common
        try:
            run(cmd+[stage],timeout=timeout)
        except (Skip,subprocess.TimeoutExpired):
            if stage.exists(): stage.unlink()
        else:
            return validate_video(stage,p,w,h)
    filt=("scale={}:{}".format(w,h)+","+hdr if hdr else "scale={}:{}".format(w,h))
    filt+=",format=nv12,hwupload"
    cmd=ffbase()+["-vaapi_device",GPU,"-i",src,"-vf",filt]+common
    if hdr: cmd+=["-color_primaries","bt709","-color_trc","bt709","-colorspace","bt709","-color_range","tv"]
    run(cmd+[stage],timeout=timeout)
    return validate_video(stage,p,w,h)
def validate_video(stage,original,w,h):
    q=probe(stage);v=video_stream(q)
    d=float(q["format"]["duration"]);orig=float(original["format"]["duration"])
    need(v and v["codec_name"]=="h264" and (v["width"],v["height"])==(w,h),"video output mismatch")
    need(abs(d-orig)<max(.8,min(3,orig*.01)),"video length mismatch")
    need(not orientation(v),"unexpected rotation tag")
    srcaudio=any(s.get("codec_type")=="audio" for s in original["streams"])
    a=next((s for s in q["streams"] if s.get("codec_type")=="audio"),None)
    need(not srcaudio or (a and a.get("codec_name")=="aac"),"output audio missing")
    need(not a or a.get("codec_name")=="aac","unexpected audio codec")
    # Read the actual beginning and end through a decoder; not just container metadata.
    for offset in (0,max(0,d-1)):
        run(ffbase()+["-ss",str(offset),"-i",stage,"-map","0:v:0","-frames:v","1","-f","null","-"],timeout=60)
    return q
def encode_poster(src,v,d,base):
    seek=min(3,max(0,d*.2))
    hdr=hdr_filter(v)
    filters=("scale=1280:2048:force_original_aspect_ratio=decrease,"+hdr if hdr else "scale=1280:2048:force_original_aspect_ratio=decrease")
    run(ffbase()+["-ss",str(seek),"-i",src,"-map","0:"+str(v["index"]),
                  "-frames:v","1","-vf",filters+",format=rgb24","-update","1",base],timeout=120)
def image_base(src,base):
    # Decode once. Some DNG encodings are unsupported by the installed RAW delegate.
    # A sufficiently large embedded JPEG is a safe alternative if ExifTool is present.
    def decode(path):
        run([MAG,"-limit","thread","1","-limit","memory","256MiB","-limit","map","512MiB",
             "-limit","disk","1GiB",str(path)+"[0]","-auto-orient","-colorspace","sRGB",
             "-strip","-resize","1280x2048>",base],timeout=240)
    try:
        decode(src)
    except (Skip,subprocess.TimeoutExpired) as original_error:
        if src.suffix.lower()!=".dng" or not EXIF:
            raise
        if base.exists():base.unlink()
        preview=base.with_name("raw-embedded-preview.jpg")
        for tag in ("JpgFromRaw","PreviewImage"):
            try:
                b=run([EXIF,"-b","-"+tag,src],text=False,timeout=60)
                if not b:continue
                preview.write_bytes(b)
                if not jpeg(preview):continue
                v=video_stream(probe(preview))
                if min(v["width"],v["height"])<240:continue
                decode(preview)
                return
            except (Skip,subprocess.TimeoutExpired):
                if base.exists():base.unlink()
        raise Skip("DNG cannot be decoded and no usable embedded JPEG: "+str(original_error))
def thumb_generate(base,target,kind,isvideo):
    size={"SM":"240x2048>","M":"320x2048>","XL":"1280x2048>"}[kind]
    if isvideo and kind=="XL": size="1024x1024>"
    run([MAG,"-limit","thread","1",base,"-strip","-resize",size,
         "-background","white","-alpha","remove","-alpha","off","-quality","88",target],timeout=90)
    need(jpeg(target),"invalid generated JPEG")
def replace_once(t,old,new):
    need(t.count(old)==1,"native index template differs: "+old[:70])
    return t.replace(old,new,1)
def parse_reference(t, reference_path, expected_size, expected_dims):
    """Validate the observed archive-19 layout. Fail closed for other layouts."""
    need(t.startswith("22 serialization::archive 19 "),"unsupported reference archive")
    needle=str(len(reference_path.encode("utf-8")))+" "+reference_path
    need(t.count(needle)==1,"reference index path mismatch")
    start=t.index(needle)
    dates=list(re.finditer(r"19 (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)",t))
    need(len(dates)==3 and dates[0].group(1)=="1970-01-01 00:00:00","reference index dates unknown")
    fields=re.match(r" ([0-9.eE+\-]+(?: [0-9]+){10})",t[dates[2].end():])
    need(fields is not None,"reference numeric fields unknown")
    nums=fields.group(1).split()
    need((int(nums[8]),int(nums[9]))==expected_dims and int(nums[10])==expected_size,"reference media dimensions or size mismatch")
    tail=re.search(r"(?m)^2 0 0 (\d+) (\d+) 0 0 ",t)
    need(tail is not None and tuple(map(int,tail.groups()))==expected_dims,"reference final dimensions mismatch")
    audio=list(re.finditer(r"(?<!\S)6 aac_lc(?= )",t))
    need(len(audio)==1,"reference must have AAC audio")
    off=dates[2].end()
    return {"path":(start,start+len(needle)),"mtime":dates[1].span(1),"taken":dates[2].span(1),
            "numbers":(off+fields.start(1),off+fields.end(1)),
            "dims":(tail.start(1),tail.end(2)),"audio":audio[0].span()}
def patch_spans(t,spans,values):
    for key in sorted(values,key=lambda k:spans[k][0],reverse=True):
        a,b=spans[key];t=t[:a]+values[key]+t[b:]
    return t
def metadata(src,side,stage,q):
    v=video_stream(q);a=next((s for s in q["streams"] if s.get("codec_type")=="audio"),None)
    fmt=q["format"];dur=int(float(fmt["duration"]))
    rn,rd=map(int,v["r_frame_rate"].split("/"))
    need(rn>0 and rd>0,"invalid preview FPS")
    w,h=v["width"],v["height"]
    vb=int(v.get("bit_rate") or 0)
    ab=int(a.get("bit_rate") or 0) if a else 0
    hz=int(a["sample_rate"]) if a else 0
    ch=a["channels"] if a else 0
    tb=int(fmt["bit_rate"])
    vi={"container_type":"mp4","ff_video_profile":-99,"frame_bitrate":tb,"frame_rate_den":rd,
        "frame_rate_num":rn,"orientation":1,"resolution_x":w,"resolution_y":h,
        "video_bitrate":vb,"video_codec":"h264","video_level":-99,"video_profile":0}
    ai={"audio_bitrate":ab,"audio_codec":"aac_lc" if a else "","channel":ch,"frequency":hz}
    original=side/INDEX
    need(original.is_file() and not original.is_symlink(),"missing original media index")
    text=original.read_text()
    need(text.startswith("22 serialization::archive 19 "),"unsupported original archive")
    stamps=re.findall(r"19 (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)",text)
    need(len(stamps)>=3,"original index date fields unknown")
    path=str(side/FILM)
    changes={"path":"{} {}".format(len(path.encode("utf-8")),path),
             "numbers":"{:.9e} {} {} {} {} {} {} {} {} {} {}".format(float(dur),ab,tb,vb,rn,rd,hz,ch,w,h,stage.stat().st_size),
             "mtime":datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
             "taken":stamps[2],"dims":"{} {}".format(w,h)}
    if not a: changes["audio"]="0 "
    return patch_spans(TEMPLATE,REF_SPANS,changes),{"duration":dur*1000,"quality":"high","video_info":vi,"audio_info":ai}
def prepare(uid,typ):
    old=snapshot(uid)
    u=old.get("unit");need(u and u["id_user"]==0 and u["type"]==typ,"unit changed")
    src=source_path(old["path"]);side=safe_side(src);stat=identity(src)
    need(stat[2]==u["filesize"],"source size differs from database")
    if typ==0:
        need(src.suffix.lower() in (".heic",".heif",".jpg",".jpeg",".png",".gif",".webp",".dng",".tif",".tiff",".bmp",".avif"),"unsupported photo extension")
        need(not any(c in str(src) for c in "[]"),"ambiguous ImageMagick filename")
    sts={x["type"]:x["status"] for x in old["thumbnail"] or []}
    need(len(sts)==len(old["thumbnail"] or []),"duplicate thumbnail rows")
    need(not any(x in (101,102) for x in sts.values()),"client conversion active")
    covers=any(sts.get(t)==2 for t in (0,1,3))
    film=typ==1 and sts.get(6)==3
    if covers: need(all(sts.get(t) in (1,2) for t in (0,1,3)),"unexpected thumbnail states")
    need(covers or film,"already repaired")
    work=RUN/"items"/str(uid);work.mkdir()
    stage=work/"stage";stage.mkdir()
    save(work/"database-before.json",old)
    changes=[];notes=[];convert=None;hash_sm=None;poster=False
    try:
        p=v=None
        if typ==1:
            p=probe(src);v=video_stream(p);need(v is not None,"no video track")
        preview=stage/FILM
        if film:
            try:
                need(not old["convert"],"existing video_convert rows; preserve")
                need(not os.path.lexists(str(side/FILM)),"existing preview; preserve")
                need(not os.path.lexists(str(side/"@eaDir"/FILM/INDEX)),"existing preview index; preserve")
                q=encode(src,p,v,preview)
                t,convert=metadata(src,side,preview,q)
                idx=stage/INDEX;idx.write_text(t,encoding="utf-8")
                changes.extend([(preview,side/FILM,GOOD/FILM),(idx,side/"@eaDir"/FILM/INDEX,GOOD/"@eaDir"/FILM/INDEX)])
            except Exception as e:
                convert=None;notes.append("video: "+str(e))
                if preview.exists():preview.unlink()
        if covers:
            added=[]
            try:
                for name in THUMBS:
                    existing=side/name
                    if os.path.lexists(str(existing)): need(jpeg(existing),"invalid existing thumbnail: "+name)
                missing=[name for name in THUMBS if not (side/name).exists()]
                if missing:
                    base=stage/"base.png"
                    if typ==0: image_base(src,base)
                    elif convert:
                        p2=probe(preview);v2=video_stream(p2)
                        encode_poster(preview,v2,float(p2["format"]["duration"]),base)
                    else: encode_poster(src,v,float(p["format"]["duration"]),base)
                    for name in missing:
                        dst=stage/name
                        kind=name.split("_")[-1].split(".")[0]
                        thumb_generate(base,dst,kind,typ==1)
                        added.append((dst,side/name,GOOD/name))
                sm=side/THUMBS[0] if (side/THUMBS[0]).exists() else stage/THUMBS[0]
                hash_sm=digest(sm,"md5").upper()
                versions=old["version"] or []
                need(len(versions)<=1,"duplicate thumbnail_version")
                if versions:
                    need(versions[0]["id_user"]==0,"thumbnail version wrong user")
                    if (side/THUMBS[0]).exists() and versions[0]["sm_size_hash"] not in (None,"",hash_sm):
                        raise Skip("existing SM hash mismatch; preserve")
                changes.extend(added);poster=True
            except Exception as e:
                notes.append("poster: "+str(e));hash_sm=None
        if not (poster or convert): raise Skip("; ".join(notes) or "nothing to repair")
        require_files=[]
        for staged,dest,ref in changes:
            require_files.append({"stage":str(staged),"dest":str(dest),"ref":str(ref),"sha":digest(staged)})
        need(identity(src)==stat,"original changed during preparation")
        return {"uid":uid,"old":old,"src":str(src),"stat":list(stat),"side":str(side),"work":str(work),
                "files":require_files,"poster":poster,"convert":convert,"hash":hash_sm,"notes":notes,"state":"prepared"}
    except Exception:
        shutil.rmtree(str(stage),ignore_errors=True)
        raise
def make_sql(job):
    uid=job["uid"];old=job["old"]
    old_json=js(old)
    tag="$check_"+secrets.token_hex(12)+"$"
    need(tag not in old_json,"unexpected SQL delimiter")
    stmts=["BEGIN;","SET LOCAL lock_timeout='5s';","SET LOCAL statement_timeout='30s';",
           "SET LOCAL standard_conforming_strings=on;",
           "LOCK TABLE thumbnail, thumbnail_version, video_convert IN SHARE ROW EXCLUSIVE MODE;",
           "SELECT id FROM unit WHERE id={} FOR UPDATE;".format(uid),
           "DO "+tag+" BEGIN IF "+snapshot_expr(uid)+" IS DISTINCT FROM "+lit(old_json)+
           "::jsonb THEN RAISE EXCEPTION 'record changed'; END IF; END; "+tag+";"]
    if job["convert"]:
        c=job["convert"]
        stmts+=["INSERT INTO video_convert (duration,quality,video_info,audio_info,id_unit) VALUES ({},'high',{}::json,{}::json,{});".format(c["duration"],lit(js(c["video_info"])),lit(js(c["audio_info"])),uid),
                "UPDATE thumbnail SET status=1 WHERE id_unit={} AND type=6;".format(uid)]
    if job["poster"]:
        h=job["hash"];vers=old["version"] or []
        stmts+=["UPDATE thumbnail SET status=1 WHERE id_unit={} AND type IN (0,1,3);".format(uid)]
        if not vers:
            stmts+=["INSERT INTO thumbnail_version (id_user,id_unit,version,sm_size_hash) VALUES (0,{},1,{});".format(uid,lit(h))]
        elif vers[0]["sm_size_hash"]!=h:
            stmts+=["UPDATE thumbnail_version SET version=version+1,sm_size_hash={} WHERE id_unit={};".format(lit(h),uid)]
    cache=str(int(time.time()))
    if cache==str(old["unit"]["cache_key"]):cache=str(int(cache)+1)
    stmts+=["UPDATE unit SET cache_key={} WHERE id={};".format(lit(cache),uid),"COMMIT;"]
    return "\n".join(stmts)
def safe_destination(job,dest):
    side=safe_side(source_path(job["old"]["path"]))
    allowed=[side/name for name in THUMBS]+[side/FILM,side/"@eaDir"/FILM/INDEX]
    need(dest in allowed,"unexpected destination")
    # Refuse symbolic link in any existing parent.
    p=dest.parent
    while p!=PHOTO:
        need(not p.is_symlink(),"redirected directory")
        p=p.parent
def place(job,entry):
    dst=Path(entry["dest"]);safe_destination(job,dst)
    need(not os.path.lexists(str(dst)),"destination appeared")
    dst.parent.mkdir(mode=0o755,parents=True,exist_ok=True)
    stage=Path(entry["stage"]);ref=Path(entry["ref"])
    fd,tmp=tempfile.mkstemp(prefix=".photos-repair-",dir=str(dst.parent))
    try:
        with os.fdopen(fd,"wb") as out,stage.open("rb") as inp:
            shutil.copyfileobj(inp,out);out.flush();os.fsync(out.fileno())
        st=ref.stat()
        os.chown(tmp,st.st_uid,st.st_gid);os.chmod(tmp,0o644)
        # Same-directory link is atomic and fails instead of overwriting.
        st=os.stat(tmp)
        entry["installed_identity"]=[st.st_dev,st.st_ino]
        save(Path(job["work"])/"journal.json",job)
        os.link(tmp,str(dst))
    finally:
        if os.path.lexists(tmp):os.unlink(tmp)
def rollback_files(job):
    # Never remove an unrelated file. The caller must verify the DB is unchanged.
    for f in reversed(job["files"]):
        dst=Path(f["dest"]);safe_destination(job,dst)
        if os.path.lexists(str(dst)):
            need(dst.is_file() and not dst.is_symlink(), "unexpected on-disk file: "+str(dst))
            st=dst.stat()
            need(f.get("installed_identity")==[st.st_dev,st.st_ino] and digest(dst)==f["sha"],
                 "file ownership uncertain: "+str(dst))
            dst.unlink()
def verify(job):
    n=snapshot(job["uid"]);s={t["type"]:t["status"] for t in n["thumbnail"] or []}
    if job["poster"]:
        need(all(s.get(t)==1 for t in (0,1,3)),"post-commit thumbnail state mismatch")
        need(n["version"] and n["version"][0]["sm_size_hash"]==job["hash"],"post-commit hash mismatch")
    if job["convert"]:
        need(s.get(6)==1 and any(c["quality"]=="high" and c["video_info"]==job["convert"]["video_info"] for c in n["convert"] or []),"post-commit video state mismatch")
    return n
def finish(job):
    work=Path(job["work"]);side=Path(job["side"])
    markers=work/"fail-markers";markers.mkdir(exist_ok=True)
    names=[]
    if job["poster"]:names += [n[:-4]+".fail" for n in THUMBS]
    if job["convert"]:names += ["SYNOPHOTO_FILM_H.fail","SYNOPHOTO_FILM_H.mp4.fail"]
    for name in names:
        p=side/name
        if p.is_file() and not p.is_symlink() and not (markers/name).exists():
            shutil.move(str(p),str(markers/name))
    if (work/"stage").exists():shutil.rmtree(str(work/"stage"))
    job["state"]="done";save(work/"journal.json",job)
def commit(job):
    work=Path(job["work"]);old=job["old"];src=Path(job["src"])
    need(identity(src)==tuple(job["stat"]),"source changed before commit")
    need(snapshot(job["uid"])==old,"DB changed before commit")
    # Recheck existing SM if it is not one of our newly staged files.
    if job["poster"] and not any(Path(f["dest"]).name==THUMBS[0] for f in job["files"]):
        need(digest(Path(job["side"])/THUMBS[0],"md5").upper()==job["hash"],"existing SM changed")
    need(disk_ok(sum(Path(f["stage"]).stat().st_size for f in job["files"])),"disk reserve")
    sql=make_sql(job);(work/"commit.sql").write_text(sql,encoding="utf-8")
    job["state"]="installing";save(work/"journal.json",job)
    try:
        for f in job["files"]:place(job,f)
        db(sql)
    except Exception as e:
        try: unchanged=snapshot(job["uid"])==old
        except Exception: unchanged=False
        if unchanged:
            try:
                rollback_files(job);job["state"]="rolled_back";save(work/"journal.json",job)
            except Exception as recover:raise Fatal("rollback conflict: "+str(recover))
        raise Fatal("commit stopped; retain journal: "+str(work)+" : "+str(e))
    # If verification fails we deliberately do not remove published files.
    try:
        n=verify(job);save(work/"database-after.json",n)
        job["state"]="committed";save(work/"journal.json",job)
        finish(job)
    except Exception as e:raise Fatal("post-commit verification needs review: "+str(work)+" "+str(e))
def recover():
    for j in ROOT.glob("unified-*/items/*/journal.json"):
        job=json.loads(j.read_text())
        state=job.get("state")
        if state not in ("installing","committed"):continue
        if snapshot(job["uid"])==job["old"]:
            rollback_files(job);job["state"]="rolled_back";save(j,job)
            log("Recovered uncommitted item "+str(job["uid"]))
        else:
            # Positive verification alone does not authorize removing any file.
            verify(job)
            for f in job["files"]:
                need(Path(f["dest"]).is_file() and digest(Path(f["dest"]))==f["sha"],"interrupted commit file mismatch")
            finish(job);log("Recovered committed item "+str(job["uid"]))
def cpu_sample():
    vals=list(map(int,Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    return sum(vals),vals[3]+vals[4]
def cpu_pct(a,b):
    total=b[0]-a[0];return max(0,min(100,100*(1-(b[1]-a[1])/total))) if total>0 else 0
def mem_pct():
    p={}
    for line in Path("/proc/meminfo").read_text().splitlines():
        fields=line.split()
        if len(fields)>1:p[fields[0].rstrip(":")]=int(fields[1])
    return 100*(1-p.get("MemAvailable",p.get("MemFree",0))/p["MemTotal"])
def preflight(reference=None, audit=False):
    global TEMPLATE,REF_SPANS,GOOD
    need(os.geteuid()==0,"run as root")
    need(PSQL,"missing psql")
    info=Path("/var/packages/SynologyPhotos/INFO").read_text()
    need(re.search(r'(?m)^version=["\']?'+re.escape(VERSION)+r'["\']?\s*$',info),"Photos version differs; stop")
    need(PHOTO.is_dir() and not PHOTO.is_symlink(),"shared folder invalid")
    if audit:return
    need(all((FF,FP,MAG,DUMP)),"missing ffmpeg7/ffprobe/ImageMagick/pg_dump")
    need(Path(GPU).exists(),"GPU not detected")
    need(reference is not None,"--reference is required for execution")
    refpath=Path(reference)
    need(refpath.is_absolute(),"reference must be an absolute original video path")
    try: rel=refpath.relative_to(PHOTO)
    except ValueError: raise Skip("reference outside shared photo root")
    refpath=source_path("/"+str(rel))
    GOOD=safe_side(refpath)
    refvideo=GOOD/FILM
    refidx=GOOD/"@eaDir"/FILM/INDEX
    need(refvideo.is_file() and not refvideo.is_symlink() and refidx.is_file() and not refidx.is_symlink(),"reference preview/index missing")
    parsed=probe(refvideo);v=video_stream(parsed)
    a=next((x for x in parsed["streams"] if x.get("codec_type")=="audio"),None)
    need(v and v["codec_name"]=="h264" and a and a["codec_name"]=="aac" and orientation(v)==0,"reference must be unrotated H.264/AAC high preview")
    for n in THUMBS: need(jpeg(GOOD/n),"reference thumbnail missing or invalid: "+n)
    TEMPLATE=refidx.read_text(encoding="utf-8")
    REF_SPANS=parse_reference(TEMPLATE,str(refvideo),refvideo.stat().st_size,(v["width"],v["height"]))
    need(disk_ok(GIB),"insufficient free space")
def main():
    global RUN,PHOTO,ROOT
    parser=argparse.ArgumentParser()
    parser.add_argument("--limit",type=int,default=12,help="default 12 mixed media; 0 means whole backlog")
    parser.add_argument("--audit",action="store_true",help="list candidate counts without changes (default)")
    parser.add_argument("--execute",action="store_true",help="allow real database and sidecar writes")
    parser.add_argument("--photo-root",default="/volume1/photo",help="absolute shared photo directory")
    parser.add_argument("--reference",help="absolute ORIGINAL video path with a known-good native high preview")
    args=parser.parse_args()
    if args.limit<0:parser.error("--limit must be nonnegative")
    PHOTO=Path(args.photo_root)
    need(PHOTO.is_absolute() and "." not in PHOTO.parts and ".." not in PHOTO.parts,"invalid photo root")
    ROOT=PHOTO.parent/"@photos-preview-repair"
    audit=args.audit or not args.execute
    preflight(args.reference,audit)
    if not audit:
        ROOT.mkdir(mode=0o700,exist_ok=True)
        need(ROOT.is_dir() and not ROOT.is_symlink() and ROOT.stat().st_uid==0,"unsafe work directory")
        os.chmod(str(ROOT),0o700)
        lock=os.open(str(ROOT/".unified.lock"),os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        recover()
    todo=candidates()
    log("CANDIDATES images={} videos={}".format(sum(t==0 for _,t in todo),sum(t==1 for _,t in todo)))
    if audit or not todo:return
    if args.limit>0:
        # Mix media kinds for the optional small trial.
        photos=collections.deque(x for x in todo if x[1]==0)
        videos=collections.deque(x for x in todo if x[1]==1)
        todo=[]
        while len(todo)<args.limit and (photos or videos):
            for q in (photos,videos):
                if q and len(todo)<args.limit:todo.append(q.popleft())
    RUN=Path(tempfile.mkdtemp(prefix="unified-"+datetime.datetime.now().strftime("%Y%m%d-%H%M%S")+"-",dir=str(ROOT)))
    (RUN/"items").mkdir()
    log("RUN DIRECTORY: "+str(RUN))
    log("Backing up four database tables (one consistent pg_dump snapshot)")
    with (RUN/"photos-db-before.sql").open("wb") as fd:
        proc=subprocess.run(["sudo","-u","postgres",DUMP,"--data-only","--no-owner",
            "-t","public.unit","-t","public.thumbnail","-t","public.thumbnail_version","-t","public.video_convert","synofoto"],stdout=fd,stderr=subprocess.PIPE,timeout=900)
        if proc.returncode:raise Fatal("pg_dump failed: "+proc.stderr.decode(errors="replace"))
    photos=collections.deque(i for i,t in todo if t==0)
    videos=collections.deque(i for i,t in todo if t==1)
    count=collections.Counter();total=len(todo);pending={};last=0;ema=0
    prev=cpu_sample();time.sleep(1)
    stop=False;fail_reason=""
    def progress(force=False):
        nonlocal last
        if force or time.time()-last>=30:
            elapsed=max(1,time.time()-START);done=count["processed"]
            eta=int((total-done)*elapsed/done) if done else None
            d={"total":total,**dict(count),"remaining":total-done,"cpu_percent":round(ema,1),"active":len(pending),"eta_seconds":eta}
            save(RUN/"progress.json",d);log(js(d));last=time.time()
    def record(uid,kind,status,notes):
        with (RUN/"results.jsonl").open("a",encoding="utf-8") as f:
            f.write(js({"id":uid,"type":kind,"status":status,"notes":notes})+"\n")
    # One GPU job; at most three image jobs. Dispatch is adaptive; running
    # encoders are never SIGSTOP'ed and database commits stay in this thread.
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        while photos or videos or pending:
            cur=cpu_sample();instant=cpu_pct(prev,cur);prev=cur
            ema=instant if last==0 else ema*.65+instant*.35
            for future in list(pending):
                if not future.done():continue
                uid,typ=pending.pop(future);count["processed"]+=1
                try:job=future.result()
                except Exception as e:
                    count["skipped"]+=1;record(uid,typ,"skipped",[str(e)])
                    if count["skipped"]<=8:log("SKIP {}: {}".format(uid,str(e)[:300]))
                    continue
                if stop:
                    count["not_committed"]+=1
                    record(uid,typ,"not_committed",["stop requested"])
                    continue
                try:
                    commit(job)
                    count["repaired"]+=1
                    count["posters"]+=int(job["poster"])
                    count["video_derivatives"]+=int(bool(job["convert"]))
                    if job["notes"]:count["partial"]+=1
                    record(uid,typ,"partial" if job["notes"] else "ok",job["notes"])
                except Skip as e:
                    count["skipped"]+=1;record(uid,typ,"skipped",[str(e)])
                    shutil.rmtree(str(Path(job["work"])/"stage"),ignore_errors=True)
                except Exception as e:
                    count["fatal"]+=1;record(uid,typ,"fatal",[str(e)])
                    stop=True;fail_reason=str(e);log("FATAL: "+fail_reason)
            if not disk_ok(GIB):stop=True;fail_reason="disk reserve reached"
            if stop:
                if not pending:break
            elif ema<78 and instant<85 and mem_pct()<83:
                active_v=sum(t==1 for _,t in pending.values())
                active_p=sum(t==0 for _,t in pending.values())
                # Start a video before filling CPU slots. Under moderate load,
                # keep two image workers; under light load allow three.
                maxp=3 if ema<50 and instant<65 and not active_v else 2
                if videos and not active_v and len(pending)<4:
                    uid=videos.popleft();pending[pool.submit(prepare,uid,1)]=(uid,1);active_v=1
                    maxp=min(maxp,2)
                while photos and active_p<maxp and len(pending)<4:
                    uid=photos.popleft();pending[pool.submit(prepare,uid,0)]=(uid,0);active_p+=1
            progress()
            if not (photos or videos or pending):break
            time.sleep(1)
    progress(True)
    log("REMAINING DATABASE CANDIDATES: "+str(len(candidates())))
    log("RESULTS: "+str(RUN/"results.jsonl"))
    if stop:raise Fatal("Batch stopped safely: "+fail_reason)
    log("ONE-SHOT RUN COMPLETE (inspect skipped/partial results; no monitoring installed)")
if __name__=="__main__":
    try:main()
    except (Skip,Fatal,BlockingIOError) as e:
        log("STOP: "+str(e));sys.exit(1)
