"""
把批注渲染成章节内的 mbk-anno 标记，并生成配套的 anno.css 样式
@author: PoxenStudio, 2026
"""

import hashlib
import re

from .errors import IssueCollector
from .models import Annotation
from .xhtml import XhtmlDocument, chapter_stylesheet_href

NAMED_HEX = {
    "red": "#f87171",
    "yellow": "#facc15",
    "green": "#4ade80",
    "blue": "#60a5fa",
    "violet": "#a78bfa",
}


def custom_color_token(color: str) -> str:
    normalized = color.lower()
    digest = hashlib.sha1(normalized.encode("ascii")).hexdigest()[:8]
    return f"c-{digest}"


def mix_white(hex_color: str, ratio: float = 0.7) -> str:
    value = hex_color.lstrip("#")
    channels = [int(value[index:index + 2], 16) for index in (0, 2, 4)]
    mixed = [round(channel * (1 - ratio) + 255 * ratio) for channel in channels]
    return "#" + "".join(f"{channel:02x}" for channel in mixed)


class AnnotationRenderer:
    def __init__(self, issues: IssueCollector):
        self.issues = issues
        self.custom_colors: dict[str, str] = {}

    def classes_for(self, annotation: Annotation) -> list[str]:
        classes = ["mbk-anno", f"mbk-anno--id-{annotation.id}"]
        if annotation.style:
            classes.append(f"mbk-anno--{annotation.style}")
        else:
            classes.append("mbk-anno--noteonly")
        if annotation.custom_color:
            token = custom_color_token(annotation.custom_color)
            if len(self.custom_colors) < 20 or annotation.custom_color in self.custom_colors:
                self.custom_colors[annotation.custom_color] = token
                classes.append(f"mbk-anno--{token}")
            else:
                classes.append("mbk-anno--yellow")
                self.issues.add("color.fallback", "自定义颜色超过 20 个，其余回退黄色", item_id=annotation.id)
        else:
            classes.append(f"mbk-anno--{annotation.color or 'yellow'}")
        return classes

    def render_chapter(
        self,
        document: XhtmlDocument,
        annotations: list[tuple[Annotation, list]],
        profiles: dict[str, str],
        allow_nested: bool = False,
    ) -> int:
        rendered = 0
        noted: set[str] = set()
        seen: set[str] = set()
        for annotation, ranges in annotations:
            if annotation.id in seen:
                continue
            seen.add(annotation.id)
            classes = self.classes_for(annotation)
            anchors = []
            for range_ in ranges[:20]:
                spans = document.wrap_range(
                    range_, classes, self.issues, annotation.id, allow_nested=allow_nested
                )
                if spans:
                    anchors.extend(spans)
                    rendered += 1
            annotation.fragments += len(anchors)
            if not anchors:
                continue
            document.add_stylesheet(chapter_stylesheet_href(document.href))
            if annotation.note and annotation.id not in noted:
                author = profiles.get(annotation.author_id, "")
                document.append_footnote(
                    annotation.id,
                    annotation.note,
                    author,
                    annotation.created_at,
                )
                document.insert_ref(anchors[0], annotation.id)
                noted.add(annotation.id)
        return rendered

    def stylesheet(self) -> str:
        css = [BASE_CSS]
        for color, hex_value in NAMED_HEX.items():
            css.append(color_css(f"mbk-anno--{color}", hex_value))
        for color, token in sorted(self.custom_colors.items()):
            css.append(color_css(f"mbk-anno--{token}", color))
        return "\n".join(css)


def strip_chapter(document: XhtmlDocument) -> tuple[int, int]:
    removed_spans = 0
    removed_notes = 0
    for note in document.soup.find_all(class_="mbk-note"):
        note.decompose()
        removed_notes += 1
    for ref in document.soup.find_all("a", class_="mbk-anno-ref"):
        ref.decompose()
    for span in document.soup.find_all("span"):
        classes = span.get("class") or []
        classes = classes.split() if isinstance(classes, str) else list(classes)
        if "mbk-anno" in classes:
            span.unwrap()
            removed_spans += 1
    for link in document.soup.find_all("link"):
        if "mybooks/anno.css" in str(link.get("href") or ""):
            link.decompose()
    if removed_spans or removed_notes:
        document.changed = True
    return removed_spans, removed_notes


def color_css(selector: str, hex_color: str) -> str:
    light = mix_white(hex_color)
    rgb = tuple(int(hex_color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    return f""".{selector}.mbk-anno--highlight {{
  background-color: {light};
  background-color: rgba({rgb[0]}, {rgb[1]}, {rgb[2]}, 0.30);
}}
.{selector}.mbk-anno--underline,
.{selector}.mbk-anno--squiggly {{
  text-decoration-color: {hex_color};
}}"""


BASE_CSS = """.mbk-anno {
  border-radius: 4px;
}
.mbk-anno--highlight {
  background-color: #fdeeb9;
  background-color: rgba(250, 204, 21, 0.30);
}
.mbk-anno--underline {
  text-decoration: underline;
  text-decoration-thickness: 2px;
  text-underline-offset: 2px;
}
.mbk-anno--squiggly {
  text-decoration: underline;
  text-decoration-style: wavy;
  text-decoration-thickness: 2px;
  text-underline-offset: 2px;
}
.mbk-anno--noteonly {
  background: none;
  text-decoration: none;
}
.mbk-anno-ref {
  font-size: 0.72em;
  vertical-align: super;
  line-height: 0;
  text-decoration: none;
  color: #b45309;
  margin: 0 0.1em;
}
.mbk-note {
  margin: 0.8em 0 0;
  padding: 0.5em 0.7em;
  border-left: 3px solid #facc15;
  background-color: transparent;
  font-size: 0.86em;
}
.mbk-note-text {
  margin: 0;
  white-space: pre-wrap;
}
.mbk-note-meta {
  margin: 0.3em 0 0;
  opacity: 0.72;
}"""
