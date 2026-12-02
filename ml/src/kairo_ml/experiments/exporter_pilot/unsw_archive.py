"""Read the public UNSW-NB15 archive using its anonymous sharing link."""
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import requests

HERE = Path(__file__).resolve().parent
SHARE = "https://unsw-my.sharepoint.com/:f:/g/personal/z5025758_ad_unsw_edu_au/EnuQZZn3XuNBjgfcUu4DIVMBLCHyoLHqOswirpOQifr1ag?e=gKWkLS"
SITE = "https://unsw-my.sharepoint.com/personal/z5025758_ad_unsw_edu_au"


class Archive:
    def __init__(self):
        self.http = requests.Session()
        response = self.http.get(SHARE, timeout=45)
        response.raise_for_status()
        self.root = parse_qs(urlsplit(response.url).query)["id"][0]

    def items(self, path, kind):
        folder = (self.root + "/" + path).rstrip("/").replace("'", "''")
        url = f"{SITE}/_api/web/GetFolderByServerRelativeUrl('{folder}')/{kind}"
        fields = "Name" if kind == "Folders" else "Name,Length"
        response = self.http.get(url, params={"$select": fields, "$top": 5000},
                                 headers={"Accept": "application/json;odata=nometadata"}, timeout=45)
        response.raise_for_status()
        return response.json()["value"]

    def open(self, path, **kwargs):
        file = (self.root + "/" + path).replace("'", "''")
        url = f"{SITE}/_api/web/GetFileByServerRelativeUrl('{file}')/$value"
        return self.http.get(url, stream=True, timeout=(20, 90), **kwargs)
import hashlib
import os


def fetch(archive, path, expected_length):
    dest = HERE/"inputs"/Path(path).name
    dest.parent.mkdir(exist_ok=True)
    if dest.exists():
        raise FileExistsError(dest)
    partial = dest.with_suffix(dest.suffix+".part")
    with archive.open(path) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("Expected whole file response")
        h = hashlib.sha256()
        with partial.open("wb") as stream:
            for block in response.iter_content(1024*1024):
                stream.write(block)
                h.update(block)
    if partial.stat().st_size != int(expected_length):
        raise IOError(f"Incomplete download: {path}")
    os.replace(partial, dest)
    return {"archive_path": path, "bytes": dest.stat().st_size, "sha256": h.hexdigest()}
