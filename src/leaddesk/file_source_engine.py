from __future__ import annotations

import asyncio
import hashlib
import json
import mimetypes
import os
import re
import struct
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote_plus, urlparse

import httpx

from leaddesk.scraper_maps import pick_user_agent

ProgressCallback = Callable[[str, str], Awaitable[None]]

GLOBAL_API_UA = "LeadDeskGlobalSearch/2.1 (https://github.com/leaddesk-local; contact@example.org)"

FILE_EXTENSIONS: set[str] = {
    "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "csv", "tsv", "txt", "rtf", "odt", "ods", "odp",
    "epub", "mobi", "md", "rst", "json", "jsonl", "xml", "yaml", "yml", "toml", "ini", "cfg", "env", "sql",
    "db", "sqlite", "parquet", "feather", "sav", "dta", "pcap", "pcapng",
    "shp", "shx", "dbf", "prj", "geojson", "topojson", "kml", "kmz", "gpkg", "gml", "gpx",
    "tif", "tiff", "asc", "las", "laz", "nc", "hdf5", "h5",
    "zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso", "img", "apk", "ipa", "jar", "war",
    "exe", "dll", "sys", "msi", "elf", "so", "dylib", "bin", "rom", "wasm",
    "py", "js", "mjs", "cjs", "ts", "tsx", "jsx", "html", "htm", "css", "scss",
    "c", "h", "cpp", "hpp", "cc", "cs", "go", "rs", "java", "kt", "php", "rb", "lua", "sh", "bat", "ps1",
    "png", "jpg", "jpeg", "webp", "gif", "svg", "ico", "bmp", "mp3", "wav", "flac", "mp4", "mkv", "mov",
}

NATURAL_FILE_TOKEN_REGEX = re.compile(
    r"\b(shp|shapefiles?|geojson|kml|kmz|gpkg|geopackage|geotiff|pdf|docx|docs|doc|xlsx|xls|csv|pptx|ppt|parquet|datasets?)\b",
    re.IGNORECASE,
)

SHP_TYPE_MAP: dict[int, str] = {
    0: "Null Shape",
    1: "Point",
    3: "PolyLine",
    5: "Polygon",
    8: "MultiPoint",
    11: "PointZ",
    13: "PolyLineZ",
    15: "PolygonZ",
    18: "MultiPointZ",
    21: "PointM",
    23: "PolyLineM",
    25: "PolygonM",
    31: "MultiPatch",
}

TEXT_EXTENSIONS: set[str] = {
    ".txt", ".md", ".rst", ".json", ".jsonl", ".geojson", ".topojson", ".kml", ".gml", ".gpx", ".prj",
    ".xml", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".csv", ".tsv", ".sql", ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".htm",
    ".css", ".scss", ".c", ".h", ".cpp", ".hpp", ".cc", ".cs", ".go", ".rs", ".java", ".kt",
    ".php", ".rb", ".lua", ".sh", ".bat", ".ps1", ".gitignore", ".env",
}

SKIP_DIR_NAMES: set[str] = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", "dist", "build",
}

PE_MACHINE_MAP: dict[int, str] = {
    0x014C: "x86 (32-bit)",
    0x8664: "x64 (AMD64)",
    0xAA64: "ARM64",
    0x01C0: "ARM",
}

CVE_REGEX = re.compile(r"^CVE-\d{4}-\d{4,}$", re.IGNORECASE)
OWNER_REPO_REGEX = re.compile(r"^([A-Za-z0-9_.-]{1,64})/([A-Za-z0-9_.-]{1,100})$")
GITHUB_REPO_URL_REGEX = re.compile(
    r"^(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?:[/?#].*)?$",
    re.IGNORECASE,
)


def format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    val = float(size)
    for unit in ("KB", "MB", "GB", "TB"):
        val /= 1024.0
        if val < 1024.0 or unit == "TB":
            return f"{val:.2f} {unit}"
    return f"{size} B"


def detect_magic_format(header: bytes, path: Path) -> str:
    if len(header) >= 4 and struct.unpack_from(">i", header, 0)[0] == 9994 and path.suffix.lower() in {".shp", ".shx"}:
        return "ESRI Shapefile Vector (.shp)" if path.suffix.lower() == ".shp" else "ESRI Shapefile Index (.shx)"
    if header.startswith(b"II*\x00") or header.startswith(b"MM\x00*"):
        return "TIFF / GeoTIFF Raster Image"
    if header.startswith(b"MZ"):
        return "PE Executable / DLL (Windows)"
    if header.startswith(b"\x7fELF"):
        return "ELF Executable / Shared Object"
    if header.startswith(b"%PDF-"):
        return "PDF Document"
    if header.startswith(b"PK\x03\x04"):
        ext = path.suffix.lower()
        if ext == ".docx":
            return "Word Document (DOCX / ZIP)"
        if ext == ".xlsx":
            return "Excel Workbook (XLSX / ZIP)"
        if ext == ".apk":
            return "Android Package (APK / ZIP)"
        if ext == ".jar":
            return "Java Archive (JAR / ZIP)"
        if ext == ".kmz":
            return "Keyhole Markup Language Compressed (KMZ / ZIP)"
        return "ZIP Archive"
    if header.startswith(b"SQLite format 3\x00"):
        return "GeoPackage Spatial Database (GPKG / SQLite)" if path.suffix.lower() == ".gpkg" else "SQLite 3 Database"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG Image"
    if header.startswith(b"\xff\xd8\xff"):
        return "JPEG Image"
    if header.startswith(b"SQLite format 3\x00"):
        return "SQLite 3 Database"
    if header.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7-Zip Archive"
    if header.startswith(b"Rar!\x1a\x07"):
        return "RAR Archive"
    if header.startswith(b"\x1f\x8b"):
        return "GZIP Archive"
    if header.startswith(b"\x00asm"):
        return "WebAssembly Binary (WASM)"
    mime, _ = mimetypes.guess_type(str(path))
    if mime:
        return mime
    if path.suffix.lower() in TEXT_EXTENSIONS:
        return "Text / Source Code"
    return "Binary / Unknown"


def parse_pe_summary(data: bytes) -> dict[str, Any]:
    """Parse basic PE COFF header and section table with strict bounds checks."""
    if len(data) < 0x40 or not data.startswith(b"MZ"):
        return {}
    pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
    if pe_offset + 24 > len(data) or data[pe_offset : pe_offset + 4] != b"PE\x00\x00":
        return {}
    machine, num_sections, timestamp, _, _, opt_size, characteristics = struct.unpack_from(
        "<HHIIIHH", data, pe_offset + 4
    )
    opt_magic = 0
    if opt_size >= 2 and pe_offset + 24 + 2 <= len(data):
        opt_magic = struct.unpack_from("<H", data, pe_offset + 24)[0]
    pe_kind = "PE32+" if opt_magic == 0x20B else "PE32" if opt_magic == 0x10B else "PE"

    sections: list[dict[str, Any]] = []
    sec_start = pe_offset + 24 + opt_size
    for i in range(min(num_sections, 32)):
        off = sec_start + i * 40
        if off + 40 > len(data):
            break
        raw_name = data[off : off + 8].split(b"\x00", 1)[0].decode("ascii", errors="replace")
        virt_size, virt_addr, raw_size, raw_ptr = struct.unpack_from("<IIII", data, off + 8)
        sec_chars = struct.unpack_from("<I", data, off + 36)[0]
        perms = (
            ("R" if sec_chars & 0x40000000 else "-")
            + ("W" if sec_chars & 0x80000000 else "-")
            + ("X" if sec_chars & 0x20000000 else "-")
        )
        sections.append(
            {
                "name": raw_name,
                "virtual_address": f"0x{virt_addr:X}",
                "virtual_size": virt_size,
                "raw_size": raw_size,
                "raw_offset": f"0x{raw_ptr:X}",
                "perms": perms,
            }
        )

    ts_iso = ""
    if timestamp > 0:
        try:
            ts_iso = datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()
        except (OSError, ValueError):
            ts_iso = str(timestamp)

    return {
        "format": pe_kind,
        "machine": PE_MACHINE_MAP.get(machine, f"0x{machine:04X}"),
        "is_dll": bool(characteristics & 0x2000),
        "timestamp_utc": ts_iso,
        "section_count": num_sections,
        "sections": sections,
    }


def parse_shapefile_header(data: bytes) -> dict[str, Any]:
    """Parse 100-byte ESRI Shapefile (.shp) main file header (magic 9994, shape type, bounding box)."""
    if len(data) < 100:
        return {}
    file_code = struct.unpack_from(">i", data, 0)[0]
    if file_code != 9994:
        return {}
    file_len_words = struct.unpack_from(">i", data, 24)[0]
    version, shape_code = struct.unpack_from("<ii", data, 28)
    xmin, ymin, xmax, ymax, zmin, zmax, mmin, mmax = struct.unpack_from("<8d", data, 36)
    return {
        "format": "ESRI Shapefile",
        "version": version,
        "shape_type": SHP_TYPE_MAP.get(shape_code, f"Code {shape_code}"),
        "declared_bytes": file_len_words * 2,
        "bbox": {
            "xmin": round(xmin, 6),
            "ymin": round(ymin, 6),
            "xmax": round(xmax, 6),
            "ymax": round(ymax, 6),
        },
        "z_range": [round(zmin, 4), round(zmax, 4)],
    }


def extract_ascii_strings(data: bytes, min_len: int = 6, limit: int = 35) -> list[str]:
    pattern = re.compile(rb"[\x20-\x7e]{" + str(min_len).encode("ascii") + rb",120}")
    seen: set[str] = set()
    out: list[str] = []
    for match in pattern.finditer(data[:512000]):
        text = match.group(0).decode("ascii", errors="ignore").strip()
        if len(text) < min_len or text in seen:
            continue
        seen.add(text)
        out.append(text)
        if len(out) >= limit:
            break
    return out


def inspect_local_file(path: Path) -> dict[str, Any]:
    """Inspect a local file down to hashes, magic bytes, PE/ZIP structure, or source preview."""
    resolved = path.resolve()
    stat = resolved.stat()
    size = stat.st_size
    modified_iso = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()

    sha256 = hashlib.sha256()
    md5 = hashlib.md5()
    head_bytes = b""
    hashed_full = size <= 64 * 1024 * 1024

    with resolved.open("rb") as fh:
        chunk = fh.read(262144)
        head_bytes = chunk
        while chunk:
            sha256.update(chunk)
            md5.update(chunk)
            if not hashed_full:
                break
            chunk = fh.read(262144)

    magic_format = detect_magic_format(head_bytes[:32], resolved)
    is_binary = b"\x00" in head_bytes[:8192]
    pe_info = parse_pe_summary(head_bytes) if head_bytes.startswith(b"MZ") else {}
    gis_info = parse_shapefile_header(head_bytes) if resolved.suffix.lower() == ".shp" else {}

    zip_entries: list[dict[str, Any]] = []
    if head_bytes.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(resolved, "r") as zf:
                for info in zf.infolist()[:40]:
                    zip_entries.append(
                        {
                            "name": info.filename,
                            "size": info.file_size,
                            "compressed": info.compress_size,
                        }
                    )
        except Exception:
            zip_entries = []

    text_preview = ""
    line_count = 0
    imports_found: list[str] = []
    urls_found: list[str] = []
    emails_found: list[str] = []
    strings_preview: list[str] = []

    if not is_binary and size <= 4 * 1024 * 1024:
        try:
            text = resolved.read_text(encoding="utf-8", errors="replace")
            lines = text.splitlines()
            line_count = len(lines)
            text_preview = "\n".join(lines[:40])[:3000]
            imports_found = list(
                dict.fromkeys(
                    m.group(0).strip()
                    for m in re.finditer(
                        r"^(?:from[ \t]+[\w.]+[ \t]+import[ \t]+[^\r\n]+|import[ \t]+[\w., ]+|#include[ \t]+[<\"][^>\"]+[>\"]|const[ \t]+\w+[ \t]*=[ \t]*require\([^)]+\))",
                        text[:80000],
                        re.MULTILINE,
                    )
                )
            )[:20]
            urls_found = list(dict.fromkeys(re.findall(r"https?://[^\s\"'<>)]{4,140}", text[:120000])))[:15]
            emails_found = list(
                dict.fromkeys(re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text[:120000]))
            )[:15]
            if resolved.suffix.lower() in {".geojson", ".json"} and '"FeatureCollection"' in text[:4000]:
                try:
                    gj = json.loads(text)
                    feats = gj.get("features") or []
                    geom_types = sorted({str((f.get("geometry") or {}).get("type") or "") for f in feats[:200] if isinstance(f, dict)} - {""})
                    gis_info = {
                        "format": "GeoJSON FeatureCollection",
                        "feature_count": len(feats),
                        "geometry_types": geom_types,
                    }
                except Exception:
                    pass
        except Exception:
            pass
    elif is_binary:
        strings_preview = extract_ascii_strings(head_bytes)

    return {
        "path": str(resolved),
        "name": resolved.name,
        "extension": resolved.suffix.lower() or "(tanpa ekstensi)",
        "size_bytes": size,
        "size_human": format_bytes(size),
        "modified_at": modified_iso,
        "magic_format": magic_format,
        "is_binary": is_binary,
        "sha256": sha256.hexdigest() if hashed_full else f"{sha256.hexdigest()} (parsial 256KB)",
        "md5": md5.hexdigest() if hashed_full else f"{md5.hexdigest()} (parsial 256KB)",
        "line_count": line_count,
        "text_preview": text_preview,
        "imports": imports_found,
        "urls": urls_found,
        "emails": emails_found,
        "pe_info": pe_info,
        "gis_info": gis_info,
        "zip_entries": zip_entries,
        "strings_preview": strings_preview,
    }


def inspect_local_directory(directory: Path, max_files: int = 200) -> dict[str, Any]:
    resolved = directory.resolve()
    files: list[dict[str, Any]] = []
    ext_counter: Counter[str] = Counter()
    total_size = 0

    for root, dirnames, filenames in os.walk(resolved):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIR_NAMES]
        for fname in filenames:
            fpath = Path(root) / fname
            try:
                st = fpath.stat()
            except OSError:
                continue
            ext = fpath.suffix.lower() or "(tanpa ekstensi)"
            ext_counter[ext] += 1
            total_size += st.st_size
            files.append(
                {
                    "name": fname,
                    "path": str(fpath),
                    "rel_path": str(fpath.relative_to(resolved)),
                    "size_bytes": st.st_size,
                    "size_human": format_bytes(st.st_size),
                    "extension": ext,
                }
            )
            if len(files) >= max_files:
                break
        if len(files) >= max_files:
            break

    largest = sorted(files, key=lambda x: x["size_bytes"], reverse=True)[:15]
    return {
        "path": str(resolved),
        "file_count_scanned": len(files),
        "truncated": len(files) >= max_files,
        "total_size_human": format_bytes(total_size),
        "extensions": [{"ext": k, "count": v} for k, v in ext_counter.most_common(12)],
        "files": largest,
    }


def search_local_workspace(keyword: str, base_dir: Path | None = None, limit: int = 25) -> list[dict[str, Any]]:
    """Search filenames and text content inside the local working directory safely."""
    term = keyword.strip().lower()
    if not term:
        return []
    root_dir = (base_dir or Path.cwd()).resolve()
    hits: list[dict[str, Any]] = []
    scanned = 0

    for root, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIR_NAMES]
        for fname in filenames:
            scanned += 1
            if scanned > 600:
                return hits
            fpath = Path(root) / fname
            rel = str(fpath.relative_to(root_dir))
            name_match = term in fname.lower() or term in rel.lower()
            snippet = ""
            line_no = 0

            if not name_match and fpath.suffix.lower() in TEXT_EXTENSIONS:
                try:
                    if fpath.stat().st_size <= 512 * 1024:
                        content = fpath.read_text(encoding="utf-8", errors="ignore")
                        pos = content.lower().find(term)
                        if pos != -1:
                            line_no = content.count("\n", 0, pos) + 1
                            line_start = content.rfind("\n", 0, pos) + 1
                            line_end = content.find("\n", pos)
                            snippet = content[line_start : (line_end if line_end != -1 else len(content))].strip()[:180]
                except OSError:
                    pass

            if name_match or snippet:
                try:
                    sz = format_bytes(fpath.stat().st_size)
                except OSError:
                    sz = "-"
                hits.append(
                    {
                        "name": fname,
                        "path": str(fpath),
                        "rel_path": rel,
                        "size_human": sz,
                        "match_type": "Nama file" if name_match else f"Isi baris {line_no}",
                        "snippet": snippet,
                    }
                )
                if len(hits) >= limit:
                    return hits
    return hits


def parse_file_query(raw: str) -> tuple[str, str, bool]:
    """Extract (clean_query, extension, is_local_forced) from a file search string."""
    text = raw.strip()
    lower = text.lower()
    if lower.startswith("local:"):
        return text[6:].strip(), "", True

    ext = ""
    prefix_map = {
        "file:": "",
        "doc:": "docx",
        "docs:": "docx",
        "docx:": "docx",
        "pdf:": "pdf",
        "xlsx:": "xlsx",
        "xls:": "xls",
        "pptx:": "pptx",
        "csv:": "csv",
        "zip:": "zip",
        "apk:": "apk",
        "iso:": "iso",
        "shp:": "shp",
        "shapefile:": "shp",
        "gis:": "shp",
        "geojson:": "geojson",
        "kml:": "kml",
        "kmz:": "kmz",
        "gpkg:": "gpkg",
        "dataset:": "csv",
    }
    for prefix, mapped_ext in prefix_map.items():
        if lower.startswith(prefix):
            ext = mapped_ext
            text = text[len(prefix) :].strip()
            break

    ft_match = re.search(r"\b(?:filetype|ext):([a-z0-9]{1,10})\b", text, re.IGNORECASE)
    if ft_match:
        ext = ft_match.group(1).lower()
        text = re.sub(r"\b(?:filetype|ext):[a-z0-9]{1,10}\b", "", text, flags=re.IGNORECASE).strip()

    if not ext:
        dot_match = re.search(r"\.([a-z0-9]{1,8})\b", text, re.IGNORECASE)
        if dot_match and dot_match.group(1).lower() in FILE_EXTENSIONS:
            ext = dot_match.group(1).lower()

    if not ext and not _try_resolve_local_path(text):
        nat_match = NATURAL_FILE_TOKEN_REGEX.search(text)
        if nat_match:
            tok = nat_match.group(1).lower()
            if tok.startswith("shapefile"):
                ext = "shp"
            elif tok in ("docs", "doc"):
                ext = "docx"
            elif tok.startswith("geopackage"):
                ext = "gpkg"
            elif tok.startswith("geotiff"):
                ext = "tif"
            elif tok.startswith("dataset"):
                ext = ""
            else:
                ext = tok
            stripped = NATURAL_FILE_TOKEN_REGEX.sub("", text, count=1).strip()
            if stripped:
                text = re.sub(r"\s{2,}", " ", stripped)

    return text or raw.strip(), ext, False


def parse_github_repo_ref(raw: str) -> tuple[str, str] | None:
    text = raw.strip()
    for prefix in ("repo:", "github:", "source:", "code:"):
        if text.lower().startswith(prefix):
            text = text[len(prefix) :].strip()
            break
    m_url = GITHUB_REPO_URL_REGEX.match(text)
    if m_url:
        return m_url.group(1), m_url.group(2)
    m_short = OWNER_REPO_REGEX.match(text)
    if m_short and not text.startswith((".", "/", "\\")):
        return m_short.group(1), m_short.group(2)
    return None


def parse_source_query(raw: str) -> tuple[str, str]:
    """Return (kind_hint, clean_query) for source/package/CVE searches."""
    text = raw.strip()
    lower = text.lower()
    if CVE_REGEX.match(text):
        return "cve", text.upper()
    for prefix, kind in (
        ("pypi:", "pypi"),
        ("pip:", "pypi"),
        ("npm:", "npm"),
        ("repo:", "repo"),
        ("github:", "repo"),
        ("source:", "search"),
        ("code:", "search"),
        ("crate:", "search"),
    ):
        if lower.startswith(prefix):
            return kind, text[len(prefix) :].strip()
    if parse_github_repo_ref(text):
        return "repo", text
    return "search", text


def _try_resolve_local_path(raw: str) -> Path | None:
    cleaned = raw.strip().strip('"').strip("'")
    if not cleaned:
        return None
    try:
        candidate = Path(cleaned)
        if candidate.exists():
            return candidate
        rel = Path.cwd() / cleaned
        if rel.exists():
            return rel
    except OSError:
        return None
    return None


async def search_hdx_datasets(client: httpx.AsyncClient, query: str, ext: str = "", rows: int = 6) -> list[dict[str, Any]]:
    """Query Humanitarian Data Exchange (HDX CKAN API) for global GIS shapefiles, GeoJSON, CSV, XLSX, PDF."""
    try:
        hq = f"{query} {ext}".strip() if ext else query
        resp = await client.get(
            "https://data.humdata.org/api/3/action/package_search",
            params={"q": hq, "rows": rows},
            headers={"User-Agent": GLOBAL_API_UA},
            timeout=8.0,
        )
        if resp.status_code != 200:
            return []
        packages = ((resp.json().get("result") or {}).get("results")) or []
        files: list[dict[str, Any]] = []
        for pkg in packages:
            pkg_title = str(pkg.get("title") or pkg.get("name") or "")[:140]
            pkg_name = str(pkg.get("name") or "")
            page_url = f"https://data.humdata.org/dataset/{pkg_name}" if pkg_name else "https://data.humdata.org"
            org = str((pkg.get("organization") or {}).get("title") or "HDX")
            for res in (pkg.get("resources") or [])[:4]:
                dl_url = str(res.get("download_url") or res.get("url") or "").strip()
                if not dl_url:
                    continue
                fmt = str(res.get("format") or "").upper() or "FILE"
                if ext and ext.upper() not in fmt and f".{ext.lower()}" not in dl_url.lower():
                    if ext.lower() == "shp" and any(g in fmt.lower() or g in dl_url.lower() for g in ("shp", "shape", "geojson", "geopackage", "gpkg", "kml", "zip")):
                        pass
                    elif len(files) >= 6:
                        continue
                size_raw = res.get("size")
                size_str = format_bytes(int(size_raw)) if isinstance(size_raw, (int, float)) and size_raw > 0 else "-"
                files.append(
                    {
                        "name": str(res.get("name") or pkg_title)[:140],
                        "dataset_title": pkg_title,
                        "format": fmt,
                        "size_human": size_str,
                        "source": f"HDX ({org})",
                        "page_url": page_url,
                        "download_url": dl_url,
                    }
                )
        return files[:16]
    except Exception:
        return []


async def search_zenodo_records(client: httpx.AsyncClient, query: str, ext: str = "", size: int = 6) -> list[dict[str, Any]]:
    """Query CERN Zenodo global open data & research repository for direct downloadable files."""
    try:
        zq = f"{query} {ext}".strip() if ext else query
        resp = await client.get(
            "https://zenodo.org/api/records",
            params={"q": zq, "size": size},
            headers={"User-Agent": GLOBAL_API_UA},
            timeout=8.0,
        )
        if resp.status_code != 200:
            return []
        hits = ((resp.json().get("hits") or {}).get("hits")) or []
        out: list[dict[str, Any]] = []
        for hit in hits:
            meta = hit.get("metadata") or {}
            title = str(meta.get("title") or hit.get("title") or "Zenodo Record")[:140]
            page_url = str((hit.get("links") or {}).get("self_html") or hit.get("doi_url") or f"https://zenodo.org/records/{hit.get('id', '')}")
            for f in (hit.get("files") or [])[:4]:
                key = str(f.get("key") or "")
                dl_url = str((f.get("links") or {}).get("self") or "")
                if not dl_url:
                    continue
                f_ext = Path(key).suffix.lstrip(".").upper() or "FILE"
                sz = int(f.get("size") or 0)
                out.append(
                    {
                        "name": key or title,
                        "dataset_title": title,
                        "format": f_ext,
                        "size_human": format_bytes(sz) if sz > 0 else "-",
                        "source": "Zenodo (CERN)",
                        "page_url": page_url,
                        "download_url": dl_url,
                    }
                )
        return out[:16]
    except Exception:
        return []


async def search_crossref_works(client: httpx.AsyncClient, query: str, rows: int = 6) -> list[dict[str, str]]:
    """Query Crossref global bibliographic & document index (150M+ global papers, reports, manuals, books)."""
    try:
        resp = await client.get(
            "https://api.crossref.org/works",
            params={"query": query, "rows": rows},
            headers={"User-Agent": GLOBAL_API_UA},
            timeout=7.0,
        )
        if resp.status_code != 200:
            return []
        items = ((resp.json().get("message") or {}).get("items")) or []
        docs: list[dict[str, str]] = []
        for it in items[:rows]:
            titles = it.get("title") or []
            title = str(titles[0] if titles else it.get("DOI") or "Publication")[:160]
            url = str(it.get("URL") or (f"https://doi.org/{it['DOI']}" if it.get("DOI") else ""))
            links = it.get("link") or []
            pdf_url = ""
            for lk in links:
                if isinstance(lk, dict) and lk.get("URL"):
                    pdf_url = str(lk["URL"])
                    break
            publisher = str(it.get("publisher") or "")
            doc_type = str(it.get("type") or "")
            if url:
                docs.append(
                    {
                        "title": title,
                        "url": url,
                        "pdf_url": pdf_url,
                        "publisher": publisher,
                        "type": doc_type,
                        "snippet": f"{publisher} ({doc_type})".strip(" ()"),
                    }
                )
        return docs
    except Exception:
        return []


async def investigate_file_target(
    raw: str,
    on_progress: ProgressCallback | None,
    web_search_fn: Callable[[httpx.AsyncClient, str], Awaitable[list[dict[str, str]]]],
    timeout_sec: float = 11.0,
) -> dict[str, Any]:
    async def step(stage: str, msg: str) -> None:
        if on_progress:
            await on_progress(stage, msg)

    clean_q, ext, is_local_forced = parse_file_query(raw)
    local_path = None if is_local_forced else _try_resolve_local_path(clean_q)

    # Mode A: Inspect an existing local file on disk
    if local_path and local_path.is_file():
        await step("local_file", f"Membedah file lokal {local_path.name} (hash, magic bytes, struktur PE/GIS/ZIP)")
        info = await asyncio.to_thread(inspect_local_file, local_path)
        facts = [
            {"label": "Nama File", "value": info["name"]},
            {"label": "Ukuran", "value": info["size_human"]},
            {"label": "Format (Magic)", "value": info["magic_format"]},
            {"label": "SHA-256", "value": info["sha256"][:24] + "..."},
            {"label": "Baris / Biner", "value": f"{info['line_count']} baris" if not info["is_binary"] else "File Biner"},
            {"label": "Diubah Terakhir", "value": info["modified_at"][:19].replace("T", " ") + " UTC"},
        ]
        return {
            "headline": info["name"],
            "summary": f"Inspeksi file lokal: {info['magic_format']} ({info['size_human']}) di {info['path']}.",
            "key_facts": facts,
            "technical": {
                "file_inspection": info,
                "pe_info": info.get("pe_info") or {},
                "gis_info": info.get("gis_info") or {},
                "zip_entries": info.get("zip_entries") or [],
            },
            "contacts": {
                "emails": info.get("emails") or [],
                "primary_email": (info.get("emails") or [""])[0],
            },
            "people": [],
            "platforms": [],
            "web_results": [{"title": u, "url": u, "snippet": "URL ditemukan di dalam file lokal"} for u in (info.get("urls") or [])],
            "search_links": [
                {"label": "Cek SHA-256 di VirusTotal", "url": f"https://www.virustotal.com/gui/search/{quote_plus(info['sha256'].split()[0])}"},
                {"label": "Cari Nama File di GitHub", "url": f"https://github.com/search?q={quote_plus(info['name'])}&type=code"},
            ],
        }

    # Mode B: Inspect an existing local directory on disk
    if local_path and local_path.is_dir():
        await step("local_dir", f"Mengindeks isi folder lokal {local_path}")
        dir_info = await asyncio.to_thread(inspect_local_directory, local_path)
        top_ext = ", ".join(f"{e['ext']} ({e['count']})" for e in dir_info["extensions"][:4]) or "-"
        return {
            "headline": f"Folder {local_path.name or str(local_path)}",
            "summary": f"Terindeks {dir_info['file_count_scanned']} file ({dir_info['total_size_human']}) di {dir_info['path']}.",
            "key_facts": [
                {"label": "Lokasi Folder", "value": dir_info["path"]},
                {"label": "File Dipindai", "value": str(dir_info["file_count_scanned"])},
                {"label": "Total Ukuran", "value": dir_info["total_size_human"]},
                {"label": "Ekstensi Dominan", "value": top_ext},
                {"label": "Status Scan", "value": "Terbatas 200 file" if dir_info["truncated"] else "Lengkap"},
                {"label": "Aksi", "value": "Klik file untuk bedah"},
            ],
            "technical": {"local_directory": dir_info},
            "contacts": {},
            "people": [],
            "platforms": [],
            "web_results": [],
            "search_links": [],
        }

    # Mode C: Forced local workspace search (`local:<keyword>`)
    if is_local_forced:
        await step("local_search", f"Mencari file & isi kode lokal yang mengandung '{clean_q}' di workspace...")
        local_hits = await asyncio.to_thread(search_local_workspace, clean_q)
        return {
            "headline": f"Pencarian Lokal: {clean_q}",
            "summary": f"Ditemukan {len(local_hits)} kecocokan nama atau isi file di direktori kerja lokal ({Path.cwd()}).",
            "key_facts": [
                {"label": "Kata Kunci Lokal", "value": clean_q},
                {"label": "Direktori Kerja", "value": str(Path.cwd())},
                {"label": "File Cocok", "value": str(len(local_hits))},
                {"label": "Aksi Cepat", "value": "Klik 'Bedah File'"},
                {"label": "Cakupan", "value": "Nama & Isi Teks"},
                {"label": "Mode", "value": "Offline Lokal"},
            ],
            "technical": {"local_files": local_hits},
            "contacts": {},
            "people": [],
            "platforms": [],
            "web_results": [],
            "search_links": [],
        }

    # Mode D: Global Multi-Portal File, GIS (.shp/.geojson/.kml), Dataset & Document Search
    await step(
        "global_file_search",
        f"Menelusuri portal data dunia (HDX Geodata, Zenodo, Crossref, Internet Archive, GitHub) untuk '{clean_q}'"
        + (f" (.{ext})" if ext else ""),
    )
    local_hits = await asyncio.to_thread(search_local_workspace, clean_q, None, 10)
    headers = {
        "User-Agent": pick_user_agent(True),
        "Accept": "application/json,text/html;q=0.9,*/*;q=0.8",
    }

    async with httpx.AsyncClient(headers=headers, follow_redirects=True, timeout=httpx.Timeout(timeout_sec)) as client:
        async def search_archive() -> list[dict[str, Any]]:
            try:
                aq = f"{clean_q} {ext}".strip() if ext else clean_q
                resp = await client.get(
                    "https://archive.org/advancedsearch.php",
                    params={
                        "q": aq,
                        "fl[]": ["identifier", "title", "mediatype", "creator", "year", "format"],
                        "rows": 8,
                        "output": "json",
                    },
                    headers={"User-Agent": GLOBAL_API_UA},
                    timeout=7.0,
                )
                if resp.status_code != 200:
                    return []
                docs = (resp.json().get("response") or {}).get("docs") or []
                items: list[dict[str, Any]] = []
                for d in docs:
                    ident = d.get("identifier")
                    if not ident:
                        continue
                    creator = d.get("creator")
                    if isinstance(creator, list):
                        creator = ", ".join(str(x) for x in creator[:2])
                    items.append(
                        {
                            "title": str(d.get("title") or ident)[:140],
                            "url": f"https://archive.org/details/{ident}",
                            "download_index_url": f"https://archive.org/download/{ident}",
                            "mediatype": str(d.get("mediatype") or "archive"),
                            "creator": str(creator or ""),
                            "year": str(d.get("year") or ""),
                        }
                    )
                return items
            except Exception:
                return []

        async def search_gh_data_repos() -> list[dict[str, Any]]:
            try:
                gq = f"{clean_q} {ext}".strip() if ext else clean_q
                r = await client.get(
                    "https://api.github.com/search/repositories",
                    params={"q": gq, "sort": "stars", "per_page": 6},
                    headers={"Accept": "application/vnd.github+json", "User-Agent": GLOBAL_API_UA},
                    timeout=7.0,
                )
                if r.status_code != 200:
                    return []
                out = []
                for item in (r.json().get("items") or [])[:6]:
                    branch = item.get("default_branch") or "main"
                    full_name = item.get("full_name") or ""
                    out.append(
                        {
                            "full_name": full_name,
                            "description": (item.get("description") or "")[:200],
                            "language": item.get("language") or "-",
                            "stars": item.get("stargazers_count", 0),
                            "license": (item.get("license") or {}).get("spdx_id") or "-",
                            "url": item.get("html_url") or "",
                            "zip_url": f"https://github.com/{full_name}/archive/refs/heads/{branch}.zip" if full_name else "",
                        }
                    )
                return out
            except Exception:
                return []

        ddg_query = f"{clean_q} filetype:{ext}" if ext else f"{clean_q} pdf OR docx OR xlsx OR csv OR shp"
        hdx_files, zenodo_files, crossref_docs, archive_items, gh_repos, web_files = await asyncio.gather(
            search_hdx_datasets(client, clean_q, ext=ext, rows=6),
            search_zenodo_records(client, clean_q, ext=ext, size=6),
            search_crossref_works(client, clean_q, rows=6),
            search_archive(),
            search_gh_data_repos(),
            web_search_fn(client, ddg_query),
        )

    direct_files = list(hdx_files) + list(zenodo_files)
    for repo in gh_repos[:3]:
        if repo.get("zip_url"):
            direct_files.append(
                {
                    "name": f"{repo['full_name']} (Source/Data ZIP)",
                    "dataset_title": repo["description"] or repo["full_name"],
                    "format": "ZIP",
                    "size_human": f"{repo['stars']} stars",
                    "source": "GitHub Repository",
                    "page_url": repo["url"],
                    "download_url": repo["zip_url"],
                }
            )

    merged_web: list[dict[str, str]] = []
    seen_web: set[str] = set()
    for item in list(web_files) + list(crossref_docs):
        u = item.get("url") or ""
        if u and u not in seen_web:
            seen_web.add(u)
            merged_web.append(item)

    pivot_links = [
        {"label": "Google Shapefile / GIS (.shp/.kml/.geojson)", "url": f"https://www.google.com/search?q={quote_plus(clean_q)}+(filetype:shp+OR+filetype:kml+OR+filetype:kmz+OR+filetype:geojson+OR+shapefile)"},
        {"label": "Google PDF", "url": f"https://www.google.com/search?q={quote_plus(clean_q)}+filetype:pdf"},
        {"label": "Google Word / Docs (.docx/.doc/.rtf)", "url": f"https://www.google.com/search?q={quote_plus(clean_q)}+(filetype:docx+OR+filetype:doc+OR+filetype:rtf)"},
        {"label": "Google Excel / CSV (.xlsx/.xls/.csv)", "url": f"https://www.google.com/search?q={quote_plus(clean_q)}+(filetype:xlsx+OR+filetype:xls+OR+filetype:csv)"},
        {"label": "Google PPT / Presentasi (.pptx/.ppt)", "url": f"https://www.google.com/search?q={quote_plus(clean_q)}+(filetype:pptx+OR+filetype:ppt)"},
        {"label": "Google ZIP / Arsip", "url": f"https://www.google.com/search?q={quote_plus(clean_q)}+filetype:zip"},
        {"label": "HDX Global Geodata & Shapefiles", "url": f"https://data.humdata.org/dataset?q={quote_plus(clean_q)}"},
        {"label": "Zenodo Open Datasets & Files", "url": f"https://zenodo.org/search?q={quote_plus(clean_q)}"},
        {"label": "GADM Global Admin Boundaries (.shp/.gpkg)", "url": "https://gadm.org/download_country.html"},
        {"label": "Natural Earth Global Vector (.shp)", "url": "https://www.naturalearthdata.com/downloads/"},
        {"label": "OpenStreetMap Overpass / Export", "url": f"https://www.openstreetmap.org/search?query={quote_plus(clean_q)}"},
        {"label": "Internet Archive", "url": f"https://archive.org/search?query={quote_plus(clean_q)}"},
        {"label": "GitHub Code & File Search", "url": f"https://github.com/search?q={quote_plus(clean_q + (' extension:' + ext if ext else ''))}&type=code"},
        {"label": "Kaggle Global Datasets", "url": f"https://www.kaggle.com/search?q={quote_plus(clean_q)}"},
        {"label": "HuggingFace Datasets", "url": f"https://huggingface.co/datasets?search={quote_plus(clean_q)}"},
    ]

    return {
        "headline": f"File & Dataset Global: {clean_q}" + (f" (.{ext})" if ext else ""),
        "summary": (
            f"Ditemukan {len(direct_files)} file siap unduh langsung (HDX/Zenodo/GitHub), "
            f"{len(archive_items)} koleksi Internet Archive, {len(merged_web)} dokumen/publikasi global, "
            f"dan {len(local_hits)} kecocokan lokal."
        ),
        "key_facts": [
            {"label": "Target File / Data", "value": clean_q},
            {"label": "Format Target", "value": f".{ext.upper()}" if ext else "Semua format"},
            {"label": "File Unduh Langsung", "value": str(len(direct_files))},
            {"label": "Internet Archive", "value": str(len(archive_items))},
            {"label": "Publikasi & Web", "value": str(len(merged_web))},
            {"label": "Repo Data GitHub", "value": str(len(gh_repos))},
        ],
        "technical": {
            "direct_files": direct_files,
            "repositories": gh_repos,
            "archive_files": archive_items,
            "local_files": local_hits,
        },
        "contacts": {},
        "people": [],
        "platforms": [],
        "web_results": merged_web,
        "search_links": pivot_links,
    }


async def investigate_source_target(
    raw: str,
    on_progress: ProgressCallback | None,
    timeout_sec: float = 10.0,
) -> dict[str, Any]:
    async def step(stage: str, msg: str) -> None:
        if on_progress:
            await on_progress(stage, msg)

    kind_hint, clean_q = parse_source_query(raw)
    headers = {
        "User-Agent": pick_user_agent(True),
        "Accept": "application/vnd.github+json,application/json;q=0.9,*/*;q=0.8",
    }

    async with httpx.AsyncClient(headers=headers, follow_redirects=True, timeout=httpx.Timeout(timeout_sec)) as client:
        # Case 1: CVE / Security Advisory lookup via OSV.dev
        if kind_hint == "cve":
            await step("osv_cve", f"Mengambil detail kerentanan publik {clean_q} dari OSV.dev...")
            cve_data: dict[str, Any] = {}
            try:
                resp = await client.get(f"https://api.osv.dev/v1/vulns/{quote_plus(clean_q)}", timeout=7.0)
                if resp.status_code == 200:
                    cve_data = resp.json()
            except Exception:
                cve_data = {}

            affected_pkgs = []
            for aff in (cve_data.get("affected") or [])[:12]:
                pkg = aff.get("package") or {}
                if pkg.get("name"):
                    affected_pkgs.append(f"{pkg.get('ecosystem', '')}:{pkg.get('name')}")
            refs = [
                {"label": r.get("type") or "Referensi", "url": r.get("url")}
                for r in (cve_data.get("references") or [])[:10]
                if r.get("url")
            ]
            return {
                "headline": clean_q,
                "summary": str(cve_data.get("summary") or cve_data.get("details") or f"Data kerentanan publik untuk {clean_q}.")[:340],
                "key_facts": [
                    {"label": "ID Kerentanan", "value": clean_q},
                    {"label": "Sumber", "value": "OSV.dev Public API"},
                    {"label": "Diterbitkan", "value": str(cve_data.get("published") or "-")[:10]},
                    {"label": "Diperbarui", "value": str(cve_data.get("modified") or "-")[:10]},
                    {"label": "Paket Terdampak", "value": str(len(affected_pkgs))},
                    {"label": "Referensi", "value": str(len(refs))},
                ],
                "technical": {"cve": {"id": clean_q, "affected": affected_pkgs, "details": str(cve_data.get("details") or "")[:1800]}},
                "contacts": {},
                "people": [],
                "platforms": [],
                "web_results": [],
                "search_links": refs or [
                    {"label": "NVD Detail", "url": f"https://nvd.nist.gov/vuln/detail/{quote_plus(clean_q)}"},
                    {"label": "GitHub Advisories", "url": f"https://github.com/advisories?query={quote_plus(clean_q)}"},
                ],
            }

        # Case 2: Direct GitHub repository deep inspection (`owner/repo`)
        repo_ref = parse_github_repo_ref(clean_q)
        if repo_ref:
            owner, repo_name = repo_ref
            await step("github_repo", f"Membedah repositori GitHub {owner}/{repo_name}, pohon file & rilis terbaru...")

            async def get_repo():
                r = await client.get(f"https://api.github.com/repos/{owner}/{repo_name}")
                return r.json() if r.status_code == 200 else {}

            async def get_contents():
                r = await client.get(f"https://api.github.com/repos/{owner}/{repo_name}/contents")
                data = r.json() if r.status_code == 200 else []
                return data if isinstance(data, list) else []

            async def get_release():
                r = await client.get(f"https://api.github.com/repos/{owner}/{repo_name}/releases/latest")
                return r.json() if r.status_code == 200 else {}

            repo_data, contents, release = await asyncio.gather(get_repo(), get_contents(), get_release())
            tree_items = [
                {
                    "name": item.get("name", ""),
                    "type": item.get("type", "file"),
                    "size_human": format_bytes(int(item.get("size") or 0)) if item.get("type") == "file" else "Folder",
                    "url": item.get("html_url") or "",
                    "download_url": item.get("download_url") or "",
                }
                for item in contents[:40]
            ]
            release_assets = [
                {
                    "name": a.get("name", ""),
                    "size_human": format_bytes(int(a.get("size") or 0)),
                    "download_url": a.get("browser_download_url") or "",
                }
                for a in (release.get("assets") or [])[:12]
            ]
            license_name = (repo_data.get("license") or {}).get("spdx_id") or "-"
            return {
                "headline": repo_data.get("full_name") or f"{owner}/{repo_name}",
                "summary": repo_data.get("description") or f"Repositori sumber terbuka {owner}/{repo_name} di GitHub.",
                "key_facts": [
                    {"label": "Repositori", "value": f"{owner}/{repo_name}"},
                    {"label": "Bahasa Utama", "value": str(repo_data.get("language") or "-")},
                    {"label": "Stars / Forks", "value": f"{repo_data.get('stargazers_count', 0)} / {repo_data.get('forks_count', 0)}"},
                    {"label": "Lisensi", "value": str(license_name)},
                    {"label": "Rilis Terbaru", "value": str(release.get("tag_name") or "-")},
                    {"label": "Default Branch", "value": str(repo_data.get("default_branch") or "main")},
                ],
                "technical": {
                    "repo_tree": tree_items,
                    "release": {
                        "tag": release.get("tag_name") or "",
                        "published_at": release.get("published_at") or "",
                        "url": release.get("html_url") or "",
                        "assets": release_assets,
                    } if release else {},
                    "topics": repo_data.get("topics") or [],
                },
                "contacts": {"website_url": repo_data.get("homepage") or repo_data.get("html_url") or ""},
                "people": [],
                "platforms": [],
                "web_results": [],
                "search_links": [
                    {"label": "Buka di GitHub", "url": f"https://github.com/{owner}/{repo_name}"},
                    {"label": "Unduh Source ZIP", "url": f"https://github.com/{owner}/{repo_name}/archive/refs/heads/{repo_data.get('default_branch') or 'main'}.zip"},
                    {"label": "Cari Kode di Repo", "url": f"https://github.com/{owner}/{repo_name}/search"},
                    {"label": "Sourcegraph", "url": f"https://sourcegraph.com/github.com/{owner}/{repo_name}"},
                ],
            }

        # Case 3: General Source / Package / Repo Search (GitHub + PyPI + npm)
        await step("source_search", f"Mencari repositori open-source & paket PyPI/npm untuk '{clean_q}'...")
        single_pkg = re.match(r"^[A-Za-z0-9._@-]{2,64}$", clean_q) is not None

        async def search_github_repos() -> list[dict[str, Any]]:
            try:
                r = await client.get(
                    "https://api.github.com/search/repositories",
                    params={"q": clean_q, "sort": "stars", "per_page": 8},
                    timeout=7.0,
                )
                if r.status_code != 200:
                    return []
                out = []
                for item in (r.json().get("items") or [])[:8]:
                    out.append(
                        {
                            "full_name": item.get("full_name", ""),
                            "description": (item.get("description") or "")[:200],
                            "language": item.get("language") or "-",
                            "stars": item.get("stargazers_count", 0),
                            "license": (item.get("license") or {}).get("spdx_id") or "-",
                            "url": item.get("html_url") or "",
                        }
                    )
                return out
            except Exception:
                return []

        async def fetch_pypi() -> dict[str, Any]:
            if not single_pkg and kind_hint != "pypi":
                return {}
            try:
                r = await client.get(f"https://pypi.org/pypi/{quote_plus(clean_q)}/json", timeout=5.0)
                if r.status_code != 200:
                    return {}
                data = r.json()
                info = data.get("info") or {}
                urls = data.get("urls") or []
                return {
                    "registry": "PyPI",
                    "name": info.get("name") or clean_q,
                    "version": info.get("version") or "",
                    "summary": info.get("summary") or "",
                    "license": (info.get("license") or "")[:80],
                    "requires_python": info.get("requires_python") or "",
                    "url": info.get("package_url") or f"https://pypi.org/project/{clean_q}/",
                    "download_url": urls[0].get("url", "") if urls else "",
                }
            except Exception:
                return {}

        async def fetch_npm() -> dict[str, Any]:
            if not single_pkg and kind_hint != "npm":
                return {}
            try:
                r = await client.get(f"https://registry.npmjs.org/{quote_plus(clean_q)}/latest", timeout=5.0)
                if r.status_code != 200:
                    return {}
                info = r.json()
                return {
                    "registry": "npm",
                    "name": info.get("name") or clean_q,
                    "version": info.get("version") or "",
                    "summary": (info.get("description") or "")[:200],
                    "license": str(info.get("license") or "")[:80],
                    "url": f"https://www.npmjs.com/package/{clean_q}",
                    "download_url": (info.get("dist") or {}).get("tarball", ""),
                }
            except Exception:
                return {}

        repos, pypi_pkg, npm_pkg = await asyncio.gather(search_github_repos(), fetch_pypi(), fetch_npm())
        packages = [p for p in (pypi_pkg, npm_pkg) if p]
        top_repo = repos[0]["full_name"] if repos else "-"

    return {
        "headline": f"Source & Repo: {clean_q}",
        "summary": f"Ditemukan {len(repos)} repositori GitHub dan {len(packages)} paket registri publik (PyPI/npm) untuk '{clean_q}'.",
        "key_facts": [
            {"label": "Target Source", "value": clean_q},
            {"label": "Repo GitHub", "value": str(len(repos))},
            {"label": "Repo Terpopuler", "value": top_repo},
            {"label": "Paket PyPI", "value": pypi_pkg.get("version") or "Tidak ada"},
            {"label": "Paket npm", "value": npm_pkg.get("version") or "Tidak ada"},
            {"label": "Aksi Cepat", "value": "Klik repo untuk bedah tree"},
        ],
        "technical": {
            "repositories": repos,
            "packages": packages,
        },
        "contacts": {},
        "people": [],
        "platforms": [],
        "web_results": [
            {"title": r["full_name"], "url": r["url"], "snippet": f"[{r['language']} | {r['stars']} stars] {r['description']}"}
            for r in repos
        ],
        "search_links": [
            {"label": "GitHub Code Search", "url": f"https://github.com/search?q={quote_plus(clean_q)}&type=code"},
            {"label": "Sourcegraph", "url": f"https://sourcegraph.com/search?q={quote_plus(clean_q)}"},
            {"label": "grep.app Code", "url": f"https://grep.app/search?q={quote_plus(clean_q)}"},
            {"label": "PyPI Search", "url": f"https://pypi.org/search/?q={quote_plus(clean_q)}"},
            {"label": "npm Search", "url": f"https://www.npmjs.com/search?q={quote_plus(clean_q)}"},
            {"label": "Crates.io (Rust)", "url": f"https://crates.io/search?q={quote_plus(clean_q)}"},
            {"label": "Stack Overflow", "url": f"https://stackoverflow.com/search?q={quote_plus(clean_q)}"},
        ],
    }
