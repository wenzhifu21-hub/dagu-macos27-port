"""Verify public source identities and emit non-deployment evidence only."""
from pathlib import Path, PurePosixPath
from urllib.request import Request, urlopen
import hashlib, json, os, re, subprocess, sys

BASE = "0bc2b005d1483ae46b3eadbe2668b43231ef0aff"
REPO = "wenzhifu21-hub/dagu-macos27-port"
REF = "refs/heads/diagnosis/dagu-ram-development-20261228"
BOARD = "hysonli1/UniXNU-uefi-dagu"
BOARD_REV = "dbfb86c09ec253a61535ea4096abe8b4f164b510"
HEADERS = "cfb93724a06ff86ff5ba971413368a7809ee42a5"
OUTER = ("board-source-evidence.json", "observer-source-evidence.json",
         "compile-results.txt", "synthetic-results.txt")
MODULE_GUID = "F4C010C0-96F1-4B49-BFDA-E982B807F44E"
def fail(msg):
    raise SystemExit(msg)
def git(root, *a, text=True):
    return subprocess.check_output(["git", "-C", str(root), *a], text=text)
def fact(b):
    return {"size": len(b), "sha256": hashlib.sha256(b).hexdigest(),
            "git_blob": hashlib.sha1(b"blob "+str(len(b)).encode()+b"\0"+b).hexdigest()}
def check_bytes(b, row):
    if fact(b) != {k: row[k] for k in ("size","sha256","git_blob")}:
        fail("source identity mismatch: "+row["path"])
    if b"\0" in b or not b:
        fail("not expected public text")
    b.decode("utf-8")
def one_path(text):
    p=PurePosixPath(text)
    if p.is_absolute() or p.as_posix()!=text or any(x in ("..",".","") for x in p.parts):
        fail("unexpected source path")
    return p
def save_json(path, obj):
    path.write_text(json.dumps(obj,sort_keys=True,indent=2)+"\n",encoding="utf-8")
def config(root):
    p=root/"porting/dagu-ram-dev/source-pins.json"
    c=json.loads(p.read_text(encoding="utf-8"))
    if (c["schema"],c["board_repository"],c["board_commit"],c["headers_commit"],
        c["observer_repository"],c["observer_commit"]) != (
            "dagu-public-source-pins-v1",BOARD,BOARD_REV,HEADERS,REPO,BASE):
        fail("unexpected source lock")
    return c
def check_checkout(root):
    if git(root,"rev-parse","HEAD^").strip()!=BASE:
        fail("wrong direct parent")
    actual=git(root,"diff","--name-status",BASE,"HEAD").splitlines()
    allow=set((root/"porting/dagu-ram-dev/new-files.txt").read_text(encoding="utf-8").splitlines())
    if set(actual)!={f"A\t{p}" for p in allow} or len(actual)!=len(allow):
        fail("wrong exact new-source list or changed existing file")
    if git(root,"status","--porcelain").strip():
        fail("dirty checkout")
    subprocess.check_call(["git","-C",str(root),"diff","--check",BASE,"HEAD"])
def audit(root, public, export):
    check_checkout(root)
    if export.exists() or public.exists():
        fail("fresh paths required")
    export.mkdir(parents=True)
    public.mkdir(parents=True)
    c=config(root)
    rows=[]
    for row in c["board_files"]:
        rel = one_path(row["path"])
        dest=public/rel
        url=f"https://raw.githubusercontent.com/{BOARD}/{BOARD_REV}/{rel.as_posix()}"
        if row["size"]<=0 or row["size"]>100000:
            fail("unexpected source size")
        with urlopen(Request(url,headers={"User-Agent":"public-source-audit"}),timeout=35) as f:
            if f.geturl()!=url:
                fail("unexpected redirected source")
            b=f.read(row["size"]+1)
        check_bytes(b,row)
        dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open("xb") as f:
            f.write(b)
        rows.append({**row,"verification":"MATCHED_PUBLIC_GIT_BLOB_AND_SHA256"})
    fdf=(public/"Platforms/Xiaomi/daguPkg/dagu.fdf").read_text(encoding="utf-8")
    module=(public/"Silicon/Silicium/SiliciumPkg/Drivers/RamManagerDxe/RamManagerDxe.inf").read_text(encoding="utf-8")
    lib=(public/"Silicon/Qualcomm/QcomPkg/Library/RamManagerLib/RamManager.c").read_text(encoding="utf-8")
    if "INF SiliciumPkg/Drivers/RamManagerDxe/RamManagerDxe.inf" not in fdf or MODULE_GUID.lower() not in module.lower() or "GetRamPartitions" not in lib:
        fail("pinned normal RAM path not shown")
    new_paths=(root/"porting/dagu-ram-dev/new-files.txt").read_text(encoding="utf-8").splitlines()
    new_source_evidence=[{"path":p,**fact(git(root,"show","HEAD:"+p,text=False))} for p in new_paths]
    save_json(export/"board-source-evidence.json",{
        "repository":BOARD, "commit":BOARD_REV, "model":c["board_model"],
        "files":rows, "new_committed_sources":new_source_evidence, "module":"RamManagerDxe","module_guid":MODULE_GUID,
        "dynamic_ram_path":"SOURCE_PATH_PRESENT_ONLY",
        "actual_ram_partition_protocol":"NOT_VERIFIED",
        "real_dagu_12gb_map":"NOT_VERIFIED",
        "device_execution":"NOT_ATTEMPTED",
        "board_wrapper_executed":False,"device_image_generated":False})
    for row in c["observer_files"]:
        p=one_path(row["path"])
        b=git(root,"show",BASE+":"+p.as_posix(),text=False)
        check_bytes(b,row)
        if git(root,"show","HEAD:"+p.as_posix(),text=False)!=b:
            fail("earlier observer source modified")
    save_json(export/"observer-source-evidence.json",{
        "repository":REPO,"commit":BASE,"run_id":c["observer_run"],
        "artifact_id":c["observer_artifact_id"],
        "artifact_sha256":c["observer_artifact_sha256"],
        "source_zip_sha256":c["observer_source_zip_sha256"],"efi_sha256":c["observer_efi_sha256"],
        "profile_config_sha256":c["observer_profile_config_sha256"],
        "profile_config_size":c["observer_profile_config_size"],
        "files":c["observer_files"],"source_identity":"MATCHED_EXISTING_GIT_OBJECTS",
        "binary_reference":"PRIOR_INDEPENDENT_NONDEPLOYMENT_RECEIPT_ONLY",
        "binary_rebuilt_this_run":False,"device_execution":"NOT_ATTEMPTED"})
    print("Pinned public source and previous observer identity matched.")
def package(root, export, result):
    check_checkout(root)
    if (os.environ.get("GITHUB_REPOSITORY"),os.environ.get("GITHUB_REF"),
        os.environ.get("GITHUB_EVENT_NAME"),os.environ.get("GITHUB_RUN_ATTEMPT"))!=(REPO,REF,"push","1"):
        fail("unexpected CI event")
    commit=git(root,"rev-parse","HEAD").strip()
    if os.environ.get("GITHUB_SHA")!=commit:
        fail("unexpected CI commit")
    run=os.environ.get("GITHUB_RUN_ID","")
    if not re.fullmatch("[1-9][0-9]*",run):
        fail("unexpected run")
    expected={"board-source-evidence.json","observer-source-evidence.json",
              "compile-results.txt","synthetic-results.txt"}
    if set(p.name for p in export.iterdir())!=expected:
        fail("unexpected evidence member")
    result_data=json.loads(result.read_text(encoding="utf-8"))
    if set(result_data)!={"board_module_compile","synthetic_checks"} or any(
        x not in {"PASS","FAIL","BLOCKED","NOT_RUN"} for x in result_data.values()):
        fail("invalid result states")
    members={}
    for name in OUTER:
        p=export/name
        if not p.is_file() or p.is_symlink() or p.resolve().parent!=export:
            fail("non-regular evidence")
        b=p.read_bytes()
        if not b or len(b)>2*1024*1024 or b"\0" in b:
            fail("invalid evidence text")
        b.decode("utf-8")
        members[name]={"size":len(b),"sha256":hashlib.sha256(b).hexdigest()}
    save_json(export/"manifest.json",{
        "schema":"dagu-development-source-evidence-v1","scope":"public-source-nondeployment-only",
        "repository":REPO,"ref":REF,"commit":commit,"run_id":run,"run_attempt":1,
        "artifact_name":"dagu-development-source-evidence-"+run,"members":members,
        "status":{"board_source_identity":"PASS","board_dynamic_ram_path":"SOURCE_PATH_PRESENT_ONLY",
                  "observer_identity":"PASS",**result_data,"device_execution":"NOT_ATTEMPTED"},
        "real_dagu_12gb_map":"NOT_VERIFIED","device_image_generated":False,"hardware_tested":False,
        "deployment_authorized":False})
if __name__=="__main__":
    if len(sys.argv)==5 and sys.argv[1] in ("audit","package"):
        root=Path(sys.argv[2]).resolve()
        a,b=map(lambda p:Path(p).resolve(),sys.argv[3:])
        (audit if sys.argv[1]=="audit" else package)(root,a,b)
    else:
        fail("usage: verify_sources.py audit ROOT PUBLIC_DIR EXPORT_DIR | package ROOT EXPORT_DIR RESULTS_JSON")
