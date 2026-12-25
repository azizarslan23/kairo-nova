"""Research & PDF report generation tools with Turkish UTF-8 font support."""

from __future__ import annotations

import html
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from config import Settings
from tools.browser_tools import fetch_webpage_fast, web_search
from tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

_WIN_TURKISH_FONTS = [
    (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\segoeuib.ttf"),
    (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"),
    (r"C:\Windows\Fonts\calibri.ttf", r"C:\Windows\Fonts\calibrib.ttf"),
    (r"C:\Windows\Fonts\tahoma.ttf", r"C:\Windows\Fonts\tahomabd.ttf"),
]

_LINUX_TURKISH_FONTS = [
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
]


def _resolve_output_path(output_path: str, title: str, default_dir: Path) -> Path:
    """Resolve destination PDF path, appending a safe filename if a directory is given."""
    safe_slug = re.sub(r"[^a-zA-Z0-9çğıöşüÇĞIÖŞÜ_\-]+", "_", title.strip()).strip("_")[:60] or "jarvis_rapor"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    default_name = f"{safe_slug}_{ts}.pdf"

    if not output_path.strip():
        target = default_dir / default_name
    else:
        raw = Path(output_path.strip()).expanduser()
        if raw.exists() and raw.is_dir():
            target = raw / default_name
        elif output_path.strip().endswith(("/", "\\")) or raw.suffix.lower() != ".pdf":
            if raw.suffix == "":
                # Treat as directory if it looks like a folder path, otherwise add .pdf
                if output_path.strip().endswith(("/", "\\")):
                    target = raw / default_name
                else:
                    target = raw.with_suffix(".pdf")
            else:
                target = raw.with_suffix(".pdf")
        else:
            target = raw

    target.parent.mkdir(parents=True, exist_ok=True)
    return target.resolve()


def _find_ttf_fonts() -> tuple[str | None, str | None]:
    candidates = _WIN_TURKISH_FONTS if os.name == "nt" else _LINUX_TURKISH_FONTS
    for regular, bold in candidates:
        if Path(regular).exists():
            return regular, (bold if Path(bold).exists() else regular)
    return None, None


def _render_pdf_with_reportlab(
    target: Path,
    title: str,
    markdown_body: str,
    sources: list[dict[str, str]] | None = None,
    subtitle: str = "",
) -> None:
    """Render a styled A4 PDF with Turkish UTF-8 font support using reportlab."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer

    font_reg_path, font_bold_path = _find_ttf_fonts()
    if font_reg_path:
        font_name = "JarvisSans"
        bold_name = "JarvisSans-Bold"
        if font_name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(font_name, font_reg_path))
        if bold_name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(bold_name, font_bold_path or font_reg_path))
    else:
        font_name = "Helvetica"
        bold_name = "Helvetica-Bold"

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "JarvisTitle",
        parent=styles["Title"],
        fontName=bold_name,
        fontSize=20,
        leading=25,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=6,
    )
    meta_style = ParagraphStyle(
        "JarvisMeta",
        parent=styles["Normal"],
        fontName=font_name,
        fontSize=9.5,
        leading=13,
        textColor=colors.HexColor("#64748B"),
        spaceAfter=14,
    )
    h1_style = ParagraphStyle(
        "JarvisH1",
        parent=styles["Heading1"],
        fontName=bold_name,
        fontSize=14,
        leading=19,
        textColor=colors.HexColor("#1E3A8A"),
        spaceBefore=12,
        spaceAfter=6,
    )
    h2_style = ParagraphStyle(
        "JarvisH2",
        parent=styles["Heading2"],
        fontName=bold_name,
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#0F172A"),
        spaceBefore=9,
        spaceAfter=4,
    )
    body_style = ParagraphStyle(
        "JarvisBody",
        parent=styles["Normal"],
        fontName=font_name,
        fontSize=10.5,
        leading=15,
        textColor=colors.HexColor("#1E293B"),
        spaceAfter=6,
    )
    bullet_style = ParagraphStyle(
        "JarvisBullet",
        parent=body_style,
        leftIndent=16,
        firstLineIndent=-8,
        spaceAfter=4,
    )
    source_style = ParagraphStyle(
        "JarvisSource",
        parent=body_style,
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#334155"),
        leftIndent=12,
        spaceAfter=3,
    )

    def _fmt_inline(line: str) -> str:
        safe = html.escape(line)
        safe = re.sub(r"\*\*(.+?)\*\*", rf"<font name='{bold_name}'>\1</font>", safe)
        return safe

    story: list[Any] = [
        Paragraph(_fmt_inline(title), title_style),
        Paragraph(
            html.escape(subtitle or f"J.A.R.V.I.S. Araştırma Raporu  •  {datetime.now().strftime('%d.%m.%Y %H:%M')}"),
            meta_style,
        ),
        HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#2563EB"), spaceAfter=12),
    ]

    for raw_line in markdown_body.splitlines():
        line = raw_line.strip()
        if not line:
            story.append(Spacer(1, 5))
            continue
        if line.startswith("### "):
            story.append(Paragraph(_fmt_inline(line[4:].strip()), h2_style))
        elif line.startswith("## "):
            story.append(Paragraph(_fmt_inline(line[3:].strip()), h1_style))
        elif line.startswith("# "):
            story.append(Paragraph(_fmt_inline(line[2:].strip()), h1_style))
        elif line.startswith(("- ", "* ")):
            story.append(Paragraph(f"• {_fmt_inline(line[2:].strip())}", bullet_style))
        elif re.match(r"^\d+\.\s+", line):
            story.append(Paragraph(_fmt_inline(line), bullet_style))
        else:
            story.append(Paragraph(_fmt_inline(line), body_style))

    if sources:
        story.append(Spacer(1, 10))
        story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#CBD5E1"), spaceAfter=8))
        story.append(Paragraph("Kaynaklar", h1_style))
        for idx, src in enumerate(sources, 1):
            stitle = html.escape(src.get("title") or src.get("url") or f"Kaynak {idx}")
            surl = html.escape(src.get("url") or "")
            if surl:
                story.append(Paragraph(f"{idx}. <b>{stitle}</b> — <font color='#2563EB'>{surl}</font>", source_style))
            else:
                story.append(Paragraph(f"{idx}. {stitle}", source_style))

    def _footer(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont(font_name, 8)
        canvas.setFillColor(colors.HexColor("#94A3B8"))
        canvas.drawString(2 * cm, 1.2 * cm, "J.A.R.V.I.S. Otomatik Rapor")
        canvas.drawRightString(A4[0] - 2 * cm, 1.2 * cm, f"Sayfa {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(
        str(target),
        pagesize=A4,
        leftMargin=2 * cm,
        rightMargin=2 * cm,
        topMargin=2 * cm,
        bottomMargin=2 * cm,
        title=title,
        author="J.A.R.V.I.S.",
    )
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)


def _escape_pdf_literal(text: str) -> str:
    """Fallback transliteration + escaping for dependency-free PDF fallback."""
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    ascii_text = text.translate(tr_map).encode("latin-1", "replace").decode("latin-1")
    return ascii_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _render_pdf_fallback_pure_python(target: Path, title: str, body: str) -> None:
    """Zero-dependency minimal PDF writer used only if reportlab is not installed."""
    lines: list[str] = [title, "=" * min(len(title), 70), f"Tarih: {datetime.now().strftime('%d.%m.%Y %H:%M')}", ""]
    for raw in body.splitlines():
        wrapped = raw.strip()
        if not wrapped:
            lines.append("")
            continue
        while len(wrapped) > 85:
            cut = wrapped.rfind(" ", 0, 85)
            cut = cut if cut > 20 else 85
            lines.append(wrapped[:cut])
            wrapped = wrapped[cut:].lstrip()
        lines.append(wrapped)

    text_ops = ["BT", "/F1 11 Tf", "50 780 Td", "14 TL"]
    for line in lines[:52]:
        text_ops.append(f"({_escape_pdf_literal(line)}) Tj T*")
    text_ops.append("ET")
    stream_bytes = "\n".join(text_ops).encode("latin-1")

    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream_bytes)} >> stream\n".encode("ascii") + stream_bytes + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    target.write_bytes(bytes(out))


def create_pdf_report(
    title: str,
    content: str,
    output_path: str = "",
    sources: list[dict[str, str]] | None = None,
    subtitle: str = "",
    default_dir: Path | None = None,
) -> dict[str, Any]:
    """Generate a PDF report from Markdown/text content and save it to disk."""
    base_dir = default_dir or (Path.home() / "Desktop")
    target = _resolve_output_path(output_path, title, base_dir)
    engine = "reportlab"
    try:
        _render_pdf_with_reportlab(target, title, content, sources=sources, subtitle=subtitle)
    except ImportError:
        logger.warning("reportlab kurulu değil; sıfır-bağımlılıklı PDF motoru kullanılıyor.")
        engine = "fallback_basic"
        full_body = content
        if sources:
            full_body += "\n\nKaynaklar:\n" + "\n".join(
                f"- {s.get('title', '')}: {s.get('url', '')}" for s in sources
            )
        _render_pdf_fallback_pure_python(target, title, full_body)

    return {
        "ok": True,
        "pdf_path": str(target),
        "send_file": str(target),
        "size_bytes": target.stat().st_size,
        "engine": engine,
    }


def register_research_pdf_tools(registry: ToolRegistry, settings: Settings) -> None:
    """Register web research + styled PDF creation tools."""
    reports_dir = settings.data_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    def _create_pdf(
        title: str,
        content: str,
        output_path: str = "",
        subtitle: str = "",
        sources: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        return create_pdf_report(
            title=title,
            content=content,
            output_path=output_path,
            sources=sources,
            subtitle=subtitle,
            default_dir=reports_dir,
        )

    async def research_and_save_pdf(
        topic: str,
        output_path: str = "",
        max_sources: int = 5,
        summary_markdown: str = "",
    ) -> dict[str, Any]:
        """Search the web for a topic, extract key findings, and save a formatted PDF report."""
        limit = max(2, min(max_sources, 10))
        search_res = await web_search(query=topic, max_results=limit)
        results = search_res.get("results", [])

        sources: list[dict[str, str]] = []
        sections: list[str] = []

        if summary_markdown.strip():
            sections.append(summary_markdown.strip())
        else:
            sections.append(f"## {topic} — Araştırma Özeti")
            sections.append(
                f"Bu rapor {datetime.now().strftime('%d.%m.%Y %H:%M')} tarihinde J.A.R.V.I.S. tarafından "
                f"web araması ve kaynak taraması yapılarak otomatik oluşturulmuştur."
            )

        sections.append("## Öne Çıkan Kaynak Bulguları")
        fetched_count = 0
        for item in results:
            url = item.get("url", "")
            stitle = item.get("title", "") or url
            snippet = item.get("snippet", "")
            sources.append({"title": stitle, "url": url})
            sections.append(f"### {stitle}")
            if snippet:
                sections.append(snippet)

            if fetched_count < 3 and url.startswith(("http://", "https://")):
                try:
                    page = await fetch_webpage_fast(url=url, max_chars=1400)
                    excerpt = page.get("text", "").strip()
                    if excerpt and excerpt != snippet:
                        sections.append(excerpt)
                    fetched_count += 1
                except Exception as exc:
                    logger.debug("Kaynak okunamadı (%s): %s", url, exc)

        if not results:
            sections.append("Web aramasından doğrudan sonuç alınamadı; lütfen farklı anahtar kelimelerle tekrar deneyin.")

        pdf_res = create_pdf_report(
            title=topic,
            content="\n\n".join(sections),
            output_path=output_path,
            sources=sources,
            subtitle=f"Konu: {topic}  •  Kaynak sayısı: {len(sources)}  •  {datetime.now().strftime('%d.%m.%Y %H:%M')}",
            default_dir=reports_dir,
        )
        pdf_res["topic"] = topic
        pdf_res["source_count"] = len(sources)
        pdf_res["sources"] = sources
        return pdf_res

    registry.register(
        name="create_pdf_report",
        description="Verilen başlık ve Markdown/metin içeriğini Türkçe karakter destekli şık bir PDF rapor olarak belirtilen yola kaydeder.",
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "PDF başlığı"},
                "content": {"type": "string", "description": "Markdown biçiminde rapor içeriği (#, ##, ###, - madde)"},
                "output_path": {
                    "type": "string",
                    "default": "",
                    "description": "Kaydedilecek dosya veya klasör yolu (ör. '~/Desktop/rapor.pdf' veya '~/Desktop')",
                },
                "subtitle": {"type": "string", "default": "", "description": "Opsiyonel alt başlık / tarih satırı"},
                "sources": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "url": {"type": "string"},
                        },
                    },
                    "description": "Opsiyonel kaynakça listesi",
                },
            },
            "required": ["title", "content"],
        },
        handler=_create_pdf,
    )

    registry.register(
        name="research_and_save_pdf",
        description="Bir konuyu internette araştırır, en iyi kaynakları tarar ve sonucu PDF olarak istenen klasöre/yola kaydeder.",
        parameters={
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "Araştırılacak konu"},
                "output_path": {
                    "type": "string",
                    "default": "",
                    "description": "PDF kayıt yolu veya klasörü (ör. '~/Desktop' veya 'C:\\Users\\...\\rapor.pdf')",
                },
                "max_sources": {"type": "integer", "default": 5, "description": "Taranacak maksimum kaynak sayısı"},
                "summary_markdown": {
                    "type": "string",
                    "default": "",
                    "description": "Varsa sentezlenmiş yönetici özeti (Markdown)",
                },
            },
            "required": ["topic"],
        },
        handler=research_and_save_pdf,
    )
