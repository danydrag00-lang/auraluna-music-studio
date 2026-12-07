"""Standalone library installation audit, independent of music production.
Run inside an internet-enabled CPU Kaggle notebook. Output only audit metadata
unless --keep-assets is explicitly requested. No credentials required.
"""
import argparse,json,shutil,sys
from pathlib import Path
from acoustic_v2_install import BANKS,install,sha

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=Path("/kaggle/temp/auraluna-acoustic-audit"))
    p.add_argument("--report",type=Path,default=Path("/kaggle/working/acoustic_v2_audit.json"))
    p.add_argument("--banks",nargs="+",choices=list(BANKS),default=["meta_piano","meta_nylon_guitar","meta_steel_guitar"])
    p.add_argument("--keep-assets",action="store_true")
    a=p.parse_args()
    a.root.mkdir(parents=True,exist_ok=True)
    a.report.parent.mkdir(parents=True,exist_ok=True)
    report={"scope":"Archive integrity, recorded file format and signal checks; not listening approval or production activation","banks":{}}
    for name in dict.fromkeys(a.banks):
        path=a.root/"acoustic_v2"/name
        try:
            if path.exists():raise RuntimeError("Existing bank present; choose a fresh audit root")
            path=install(name,a.root)
            manifest=json.loads((path/"manifest.json").read_text())
            flagged=[r["file"] for r in manifest["samples"] if r["review_required"]]
            report["banks"][name]={"status":"review_required" if flagged else "technical_audit_passed","count":len(manifest["samples"]),"flagged":flagged,"archive_sha256":manifest["source_sha256"],"license":manifest["license"],"listening_review":"pending","assets_retained":a.keep_assets}
            if not a.keep_assets:shutil.rmtree(path)
        except Exception as exc:
            report["banks"][name]={"status":"failed","error":str(exc)}
        finally:
            a.report.write_text(json.dumps(report,indent=2))
            print(json.dumps(report["banks"][name]),flush=True)
    return int(any(b["status"]!="technical_audit_passed" for b in report["banks"].values()))
if __name__=="__main__":sys.exit(main())
