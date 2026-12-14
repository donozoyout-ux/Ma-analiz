"""Read snapshots only. Use a disposable signing key and an in-memory bucket."""
import argparse
from io import BytesIO
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from app.jobs import v75
from app.storage import v68
from app.analysis.v75 import calibrate
from app.archive.versioned_archive import Archive


class Local(v75.InMemoryObjectStore):
    def list_objects_v2(self, Bucket, Prefix, MaxKeys):
        return {"Contents":[{"Key":k} for k in sorted(self._objects) if k.startswith(Prefix)][:MaxKeys]}

    def get_object(self, key=None, *, Bucket=None, Key=None):
        if key is not None:
            return super().get_object(key)
        raw=super().get_object(Key)
        return dict(ContentLength=len(raw),Body=BytesIO(raw))


def rehearse(root, folder, seed, cal):
    prepared=v75.run(root,folder,cal)
    signer=Ed25519PrivateKey.generate()
    store=Local()
    plan,files=v75.release(folder,prepared,None,signer)
    first=v75.sync(store,plan,files)
    repeat=v75.sync(store,*v75.release(folder,prepared,None,signer))
    reader=v68.Reader(seed,signer.public_key().public_bytes_raw().hex())
    result=reader.poll(store)
    if result.get("v75")!=prepared[2] or repeat:
        raise ValueError("READBACK")
    report=dict(writes=first,rerun=repeat,production_writes=0,bytes=sum(map(len,files.values())),
                predictions=len(result["predictions"]),analyses=len(result["analyses"]),
                stats=result["v75"]["stats"],plan=plan)
    v75.daily.checkpoint(folder/"rehearsal.json",report)
    return report


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for field in ("root","folder","seed","archive"):
        parser.add_argument("--"+field,type=Path,required=True)
    parser.add_argument("--pin",required=True)
    args=parser.parse_args()
    args.folder.mkdir(parents=True,exist_ok=True)
    path=args.folder/"cal-v2.json"
    if not path.exists():
        source=Archive(lambda k:(args.archive/k).read_bytes(),args.pin)
        v75.daily.checkpoint(path,calibrate(source,v75.daily.clock()))
    cal=v75.daily.read_file(path)
    if cal["archive"]!=args.pin:
        raise ValueError("ARCHIVE_CHANGED")
    data=rehearse(args.root,args.folder,v75.daily.read_file(args.seed),cal)
    print({k:v for k,v in data.items() if k!="plan"})
