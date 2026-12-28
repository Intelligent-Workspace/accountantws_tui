"""Word, Excel and PowerPoint files (.docx/.xlsx/.pptx and their template forms).

These are ZIP files of XML. We rewrite the text inside the XML, remove the places personal data hides
(comments, thumbnails, embedded objects, document properties, revision authors), send embedded pictures
through the image pipeline, then re-read the result and refuse it if anything is left."""
from __future__ import annotations

import io
import posixpath
import re
import tempfile
import zipfile
from collections import Counter
from pathlib import Path

from lxml import etree
from PIL import Image

from ..findings import Finding, resolve_overlaps
from ..marks import tally  # noqa: F401  (kept for symmetry with the other handlers)
from .base import CannotRedact, RedactedFile
from .image import ImageRedactor
from .toolkit import Toolkit

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

WORD_SUFFIXES = {".docx", ".dotx"}
SHEET_SUFFIXES = {".xlsx", ".xltx"}
SLIDE_SUFFIXES = {".pptx", ".potx", ".ppsx"}
MACRO_SUFFIXES = {".docm", ".dotm", ".xlsm", ".xltm", ".pptm", ".potm", ".ppsm"}
PICTURE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp"}

# Parts that exist only to carry personal or hidden data. They are removed, with every reference to them.
REMOVED_PARTS = [re.compile(p) for p in (
    r"^docProps/thumbnail\..*", r"^docProps/custom\.xml$", r"^customXml/.*", r"^word/comments.*\.xml$", r"^word/people\.xml$",
    r"^xl/comments.*\.xml$", r"^xl/threadedComments/.*", r"^xl/persons/.*", r"^ppt/comments/.*", r"^ppt/commentAuthors\.xml$", r"^ppt/authors\.xml$",
    r"^.*/commentsDrawing.*\.vml$", r"^.*/embeddings/.*", r"^.*/printerSettings/.*", r"^.*/activeX/.*", r"^.*/ink/.*", r"^.*vbaProject.*")]
TEXT_PARTS = {
    "word": (re.compile(r"^word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml$"), {W + "p"}, {W + "t", W + "delText", W + "instrText"}),
    "slides": (re.compile(r"^ppt/(slides|slideLayouts|slideMasters|notesSlides|notesMasters|handoutMasters)/.*\.xml$|^ppt/diagrams/(data|drawing).*\.xml$"), {A + "p"}, {A + "t"}),
    "drawings": (re.compile(r"^(xl|word|ppt)/(drawings|charts)/.*\.xml$"), {A + "p", C + "pt"}, {A + "t", C + "v"}),
}
MINIMAL_CORE = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"/>'
MINIMAL_APP = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"/>'
REVISION_ATTRIBUTES = {W + "author", W + "initials", W + "date"}


class Package:
    """The parts of an Office file, in memory."""

    def __init__(self, parts: dict[str, bytes]):
        self.parts = parts

    def xml(self, name: str) -> etree._Element:
        return etree.fromstring(self.parts[name], etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False))

    def set_xml(self, name: str, root: etree._Element) -> None:
        self.parts[name] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)

    def remove_unwanted_parts(self) -> list[str]:
        removed = [n for n in self.parts if any(p.match(n) for p in REMOVED_PARTS)]
        for name in removed:
            del self.parts[name]
        if removed:
            self._drop_references(set(removed))
        return removed

    def _drop_references(self, removed: set[str]) -> None:
        for rels_name in [n for n in self.parts if n.endswith(".rels")]:
            base = posixpath.dirname(posixpath.dirname(rels_name))
            root = self.xml(rels_name)
            dropped_ids = set()
            for rel in list(root):
                if rel.get("TargetMode") == "External":
                    if rel.get("Type", "").endswith("/attachedTemplate"):
                        dropped_ids.add(rel.get("Id"))
                        root.remove(rel)
                    continue
                target = rel.get("Target", "")
                target = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(base, target))
                if target in removed:
                    dropped_ids.add(rel.get("Id"))
                    root.remove(rel)
            if dropped_ids:
                self.set_xml(rels_name, root)
                owner = posixpath.join(base, posixpath.basename(rels_name)[: -len(".rels")]).lstrip("/")
                if owner in self.parts:
                    self._drop_ids_from(owner, dropped_ids)
        content_types = self.xml("[Content_Types].xml")
        for override in list(content_types.iter(CT + "Override")):
            if override.get("PartName", "").lstrip("/") in removed:
                content_types.remove(override)
        self.set_xml("[Content_Types].xml", content_types)

    _WHOLE_ELEMENT = {"legacyDrawing", "legacyDrawingHF", "OLEObject", "oleObject", "control", "controls"}

    def _drop_ids_from(self, part: str, ids: set[str]) -> None:
        """The part still names relationships that no longer exist (a comments drawing, an embedded object...):
        remove the element, or just the dangling attribute, so Office does not report a corrupt file."""
        root = self.xml(part)
        for element in list(root.iter()):
            for key in [k for k in element.attrib if k.startswith(R) and element.attrib[k] in ids]:
                if etree.QName(element).localname in self._WHOLE_ELEMENT and element.getparent() is not None:
                    element.getparent().remove(element)
                    break
                del element.attrib[key]
        self.set_xml(part, root)

    def dangling_references(self) -> list[str]:
        problems = []
        for name in self.parts:
            if not name.endswith(".xml") or name == "[Content_Types].xml":
                continue
            rels_name = posixpath.join(posixpath.dirname(name), "_rels", posixpath.basename(name) + ".rels")
            ids = {rel.get("Id") for rel in self.xml(rels_name)} if rels_name in self.parts else set()
            for element in self.xml(name).iter():
                for key, value in element.attrib.items():
                    if key.startswith(R) and key[len(R):] in ("id", "embed", "link", "pict") and value not in ids:
                        problems.append(f"{name}: {value}")
        return problems

    def write(self, path: Path) -> None:
        """A ZIP with fixed order, timestamps and permissions: the same input always gives the same bytes."""
        path.parent.mkdir(parents=True, exist_ok=True)
        names = sorted(self.parts, key=lambda n: (n != "[Content_Types].xml", n))
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for name in names:
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o600 << 16
                archive.writestr(info, self.parts[name])


class FlatText:
    """All the text nodes of one XML part as one string (paragraph breaks as newlines), so detectors see context
    across runs and neighbouring paragraphs, and findings can be written back into the right nodes."""

    def __init__(self, root: etree._Element, containers: set[str], text_tags: set[str]):
        self.nodes, owners = [], []
        for element in root.iter():
            if element.tag in text_tags:
                self.nodes.append(element)
                owners.append(self._owner(element, containers))
        self.texts = [node.text or "" for node in self.nodes]
        pieces, self.offsets, cursor = [], [], 0
        for index, text in enumerate(self.texts):
            if index and owners[index] is not owners[index - 1]:
                pieces.append("\n")
                cursor += 1
            self.offsets.append(cursor)
            pieces.append(text)
            cursor += len(text)
        self.text = "".join(pieces)

    @staticmethod
    def _owner(element, containers):
        parent = element.getparent()
        while parent is not None and parent.tag not in containers:
            parent = parent.getparent()
        return parent

    def apply(self, findings: list[Finding], token_for) -> None:
        for finding in sorted(findings, key=lambda f: -f.start):
            placed = False
            for index in range(len(self.nodes)):
                start, end = self.offsets[index], self.offsets[index] + len(self.texts[index])
                if end <= finding.start or start >= finding.end:
                    continue
                local_start, local_end = max(finding.start, start) - start, min(finding.end, end) - start
                insert = "" if placed else token_for(finding)
                self.texts[index] = self.texts[index][:local_start] + insert + self.texts[index][local_end:]
                placed = True
        for node, text in zip(self.nodes, self.texts):
            if text != (node.text or ""):
                node.text = text
                node.set(XML_SPACE, "preserve") if node.tag.endswith("}t") else None


class OoxmlRedactor:
    suffixes = frozenset(WORD_SUFFIXES | SHEET_SUFFIXES | SLIDE_SUFFIXES | MACRO_SUFFIXES)

    def __init__(self, toolkit: Toolkit, images: ImageRedactor):
        self._kit, self._images = toolkit, images

    def redact(self, source: Path, destination: Path) -> RedactedFile:
        suffix = destination.suffix.lower()
        if suffix in MACRO_SUFFIXES:
            raise CannotRedact(f"macro-enabled Office file ({suffix}) is not supported")
        try:
            with zipfile.ZipFile(source) as archive:
                package = Package({n: archive.read(n) for n in archive.namelist() if not n.endswith("/")})
            package.xml("[Content_Types].xml")
        except (zipfile.BadZipFile, KeyError, etree.XMLSyntaxError) as error:
            raise CannotRedact("not a valid Office file (or it is password-protected)") from error
        counts: Counter = Counter()
        package.remove_unwanted_parts()
        self._reset_properties(package)
        self._redact_pictures(package, counts)
        self._redact_texts(package, suffix, counts)
        self._redact_links(package, counts)
        package.write(destination)
        self._verify(destination, suffix)
        return RedactedFile(destination, counts)

    # ------------------------------------------------------------------ properties and revisions
    @staticmethod
    def _reset_properties(package: Package) -> None:
        for name, minimal in (("docProps/core.xml", MINIMAL_CORE), ("docProps/app.xml", MINIMAL_APP)):
            if name in package.parts:
                package.parts[name] = minimal

    # ------------------------------------------------------------------ embedded pictures
    def _redact_pictures(self, package: Package, counts: Counter) -> None:
        for name in sorted(n for n in package.parts if "/media/" in n):
            suffix = posixpath.splitext(name)[1].lower()
            if suffix not in PICTURE_SUFFIXES:
                raise CannotRedact(f"embedded picture format {suffix or '(none)'} ({posixpath.basename(name)}) cannot be checked for personal data")
            try:
                with Image.open(io.BytesIO(package.parts[name])) as picture:
                    frame = picture.copy()
            except Exception as error:
                raise CannotRedact(f"embedded picture {posixpath.basename(name)} is not readable") from error
            redacted, found = self._images.redact_embedded(frame)
            counts += found
            with tempfile.TemporaryDirectory() as folder:
                target = Path(folder) / f"picture{suffix}"
                written = self._images._write([redacted], target)
                package.parts[name] = written.read_bytes() if written.suffix == suffix else self._as_original_format(redacted, suffix)

    @staticmethod
    def _as_original_format(image: Image.Image, suffix: str) -> bytes:
        buffer = io.BytesIO()
        image.save(buffer, format={"jpg": "JPEG", "jpeg": "JPEG", "tif": "TIFF", "tiff": "TIFF"}.get(suffix.lstrip("."), suffix.lstrip(".").upper()))
        return buffer.getvalue()

    # ------------------------------------------------------------------ text
    def _redact_texts(self, package: Package, suffix: str, counts: Counter) -> None:
        text = self._kit.text
        sheet_spans: dict[int, list[Finding]] = {}
        if suffix in SHEET_SUFFIXES:
            self._check_sheet_names(package)
            sheet_spans = self._redact_sheets(package, counts)
        for name in sorted(package.parts):
            if not name.endswith(".xml"):
                continue
            if suffix in SHEET_SUFFIXES and name == "xl/sharedStrings.xml":
                self._redact_shared_strings(package, name, sheet_spans, counts)
                continue
            for pattern, containers, tags in TEXT_PARTS.values():
                if pattern.match(name):
                    root = package.xml(name)
                    self._strip_revisions(root)
                    flat = FlatText(root, containers, tags)
                    findings = text.find(flat.text)
                    flat.apply(findings, text.tokens.token)
                    counts.update(f.category for f in findings)
                    package.set_xml(name, root)
                    break

    @staticmethod
    def _strip_revisions(root: etree._Element) -> None:
        for element in list(root.iter(W + "del")):   # text deleted under "track changes" is still stored: drop it
            element.getparent().remove(element)
        for element in root.iter():
            for attribute in REVISION_ATTRIBUTES & set(element.attrib):
                del element.attrib[attribute]
        for tag in (W + "commentRangeStart", W + "commentRangeEnd", W + "commentReference", W + "attachedTemplate"):
            for element in list(root.iter(tag)):
                element.getparent().remove(element)

    # ------------------------------------------------------------------ spreadsheets
    def _check_sheet_names(self, package: Package) -> None:
        if "xl/workbook.xml" in package.parts:
            for sheet in package.xml("xl/workbook.xml").iter(S + "sheet"):
                if self._kit.text.find(sheet.get("name", "")):
                    raise CannotRedact("a sheet name contains personal data; rename the sheet first")

    def _cell_findings(self, value: str, contexts: list[str]) -> list[Finding]:
        """Findings inside one cell's value. A bare number has no label of its own, so it is also tested
        behind the cell to its left and its column header."""
        found = list(self._kit.text.find(value))
        for context in contexts:
            prefix = f"{context}: "
            found += [Finding(f.category, f.start - len(prefix), f.end - len(prefix), f.value, f.key)
                      for f in self._kit.text.find(prefix + value) if f.start >= len(prefix)]
        return resolve_overlaps(found)

    def _redact_sheets(self, package: Package, counts: Counter) -> dict[int, list[Finding]]:
        shared = self._shared_strings(package)
        shared_hits: dict[int, list[Finding]] = {}
        for name in sorted(n for n in package.parts if re.match(r"^xl/worksheets/sheet\d*\.xml$", n)):
            root = package.xml(name)
            headers: dict[str, str] = {}
            for row in root.iter(S + "row"):
                left = ""
                for cell in row.iter(S + "c"):
                    column = re.sub(r"\d", "", cell.get("r", ""))
                    value, kind = self._cell_value(cell, shared)
                    if not value:
                        continue
                    contexts = [c for c in (left, headers.get(column, "")) if c]
                    findings = self._cell_findings(value, contexts)
                    if findings:
                        counts.update(f.category for f in findings)
                        self._write_cell(cell, self._replace(value, findings))
                        if kind == "s":
                            shared_hits.setdefault(int(cell.get("_sst", -1)), []).extend(findings)
                    if kind in ("s", "inlineStr", "str") and not value.replace(".", "").isdigit():
                        headers.setdefault(column, value)
                        left = value
                    else:
                        left = ""
            for cell in root.iter(S + "c"):
                cell.attrib.pop("_sst", None)
            package.set_xml(name, root)
        return shared_hits

    def _replace(self, value: str, findings: list[Finding]) -> str:
        out, cursor = [], 0
        for finding in findings:
            out += [value[cursor:finding.start], self._kit.text.tokens.token(finding)]
            cursor = finding.end
        out.append(value[cursor:])
        return "".join(out)

    @staticmethod
    def _shared_strings(package: Package) -> list[str]:
        if "xl/sharedStrings.xml" not in package.parts:
            return []
        return ["".join(t.text or "" for t in si.iter(S + "t") if not any(a.tag == S + "rPh" for a in t.iterancestors())) for si in package.xml("xl/sharedStrings.xml").iter(S + "si")]

    @staticmethod
    def _cell_value(cell, shared: list[str]) -> tuple[str, str]:
        kind = cell.get("t", "n")
        if kind == "s":
            value = cell.find(S + "v")
            if value is not None and value.text and value.text.isdigit() and int(value.text) < len(shared):
                cell.set("_sst", value.text)
                return shared[int(value.text)], "s"
            return "", kind
        if kind == "inlineStr":
            return "".join(t.text or "" for t in cell.iter(S + "t")), kind
        if kind in ("str", "n"):
            value = cell.find(S + "v")
            return (value.text or "") if value is not None else "", kind if kind == "str" else "n"
        return "", kind

    @staticmethod
    def _write_cell(cell, text: str) -> None:
        """Store the redacted text directly in the cell (as an inline string), whatever it held before."""
        for child in list(cell):
            if child.tag in (S + "v", S + "is", S + "f"):
                cell.remove(child)
        cell.set("t", "inlineStr")
        inline = etree.SubElement(cell, S + "is")
        etree.SubElement(inline, S + "t").text = text

    def _redact_shared_strings(self, package: Package, name: str, hits: dict[int, list[Finding]], counts: Counter) -> None:
        root = package.xml(name)
        for phonetic in list(root.iter(S + "rPh")):
            phonetic.getparent().remove(phonetic)
        for index, item in enumerate(root.iter(S + "si")):
            if index in hits:   # strings found through their cell context: apply those same spans here
                flat = FlatText(item, {S + "si"}, {S + "t"})
                flat.apply(resolve_overlaps(hits[index]), self._kit.text.tokens.token)
        flat = FlatText(root, {S + "si"}, {S + "t"})
        findings = self._kit.text.find(flat.text)
        flat.apply(findings, self._kit.text.tokens.token)
        counts.update(f.category for f in findings)
        package.set_xml(name, root)

    # ------------------------------------------------------------------ links
    def _redact_links(self, package: Package, counts: Counter) -> None:
        """Hyperlink targets can hold an email, a phone number or a local folder path."""
        for name in [n for n in package.parts if n.endswith(".rels")]:
            root = package.xml(name)
            changed = False
            for rel in root:
                target = rel.get("Target", "")
                if rel.get("TargetMode") == "External" and (self._kit.text.find(target) or re.match(r"(?i)^(file:|[a-z]:\\|\\\\)", target)):
                    counts.update(f.category for f in self._kit.text.find(target))
                    rel.set("Target", "about:blank")
                    changed = True
            if changed:
                package.set_xml(name, root)

    # ------------------------------------------------------------------ verification
    def _verify(self, path: Path, suffix: str) -> None:
        with zipfile.ZipFile(path) as archive:
            package = Package({n: archive.read(n) for n in archive.namelist()})
        for name in package.parts:
            if any(p.match(name) for p in REMOVED_PARTS):
                raise CannotRedact(f"verification failed: {name} is still in the file")
            if name.endswith((".xml", ".rels")):
                root = package.xml(name)
                attributes = (value for element in root.iter() for key, value in element.attrib.items() if key in ("Target", "name", "uri"))
                text = "\n".join(root.itertext()) + "\n" + "\n".join(attributes)
                if self._kit.text.find(text, strict=True):   # strict: a wrong label-based guess must not reject good output
                    raise CannotRedact(f"verification failed: personal data still present in {name}")
            if "/media/" in name:
                with Image.open(io.BytesIO(package.parts[name])) as picture:
                    if self._kit.planner.plan_text_strict(self._kit.ocr.read(picture.convert("RGB")).page_text):
                        raise CannotRedact(f"verification failed: personal data still visible in picture {name}")
        if package.dangling_references():
            raise CannotRedact(f"verification failed: the file refers to parts that no longer exist ({package.dangling_references()[0]})")
        if suffix in SHEET_SUFFIXES:
            self._verify_sheet_cells(package)
        self._check_opens(path, suffix)

    def _verify_sheet_cells(self, package: Package) -> None:
        shared = self._shared_strings(package)
        for name in sorted(n for n in package.parts if re.match(r"^xl/worksheets/sheet\d*\.xml$", n)):
            headers: dict[str, str] = {}
            for row in package.xml(name).iter(S + "row"):
                left = ""
                for cell in row.iter(S + "c"):
                    column = re.sub(r"\d", "", cell.get("r", ""))
                    value, kind = self._cell_value(cell, shared)
                    if not value:
                        continue
                    if [f for f in self._cell_findings(value, [c for c in (left, headers.get(column, "")) if c]) if not f.guessed]:
                        raise CannotRedact(f"verification failed: personal data still present in a cell of {name}")
                    if kind in ("s", "inlineStr", "str") and not value.replace(".", "").isdigit():
                        headers.setdefault(column, value)
                        left = value
                    else:
                        left = ""

    @staticmethod
    def _check_opens(path: Path, suffix: str) -> None:
        """The result must still be a working Office file."""
        try:
            if suffix in WORD_SUFFIXES:
                import docx
                docx.Document(str(path))
            elif suffix in SHEET_SUFFIXES:
                import openpyxl
                openpyxl.load_workbook(path).close()
            else:
                import pptx
                pptx.Presentation(str(path))
        except Exception as error:
            raise CannotRedact(f"verification failed: the redacted file does not open cleanly ({type(error).__name__})") from error
