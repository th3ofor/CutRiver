from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib import colors
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase.pdfmetrics import registerFontFamily
from datetime import datetime
import os

# ------------ Шрифты ------------
def _register_fonts():
    try:
        pdfmetrics.getFont("DejaVuSans")
    except Exception:
        pdfmetrics.registerFont(TTFont("DejaVuSans", os.path.join("fonts", "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("DejaVuSans-Bold", os.path.join("fonts", "DejaVuSans-Bold.ttf")))
        registerFontFamily("DejaVuSans", normal="DejaVuSans", bold="DejaVuSans-Bold")

# ------------ Отчёт: две поверхности ------------
def build_pdf(result,
              input_initial: str,
              input_final: str,
              out_path: str):
    _register_fonts()

    st_title = ParagraphStyle("ttl", fontName="DejaVuSans-Bold", fontSize=18, leading=22)
    st_norm  = ParagraphStyle("n",   fontName="DejaVuSans",      fontSize=10.5, leading=14)

    agg_desc = {
        "mean": "среднее по точкам в ячейке",
        "min":  "минимум (shoal) по точкам в ячейке",
        "p10":  "нижний перцентиль p10 по точкам в ячейке"
    }.get(result.agg_mode, "-")

    surf_desc = {"grid": "Grid (регулярная сетка)",
                 "tin":  "TIN (линейная интерполяция по триангуляции)"}[result.surface_mode]

    cover_desc = {"intersection": "пересечение покрытий",
                  "union_idw":    "объединение покрытий с IDW-дозаполнением"}[result.cover_mode]

    data = [
        ["Показатель", "Значение"],
        ["Общий извлечённый объём", f"{result.volume_total_incl_overcut:,.2f} м³".replace(",", " ")],
        [f"Объём до Hпр = {result.project_level:.3f} м", f"{result.volume_to_project:,.2f} м³".replace(",", " ")],
        ["Перекоп", f"{result.volume_overcut_any:,.2f} м³".replace(",", " ")],
        ["Максимальная толщина снятого слоя", f"{result.max_removed_thickness:.3f} м"],
    ]
    tbl = Table(data, colWidths=[320, 180])
    tbl.setStyle(TableStyle([
        ("FONTNAME", (0,0), (-1,-1), "DejaVuSans"),
        ("BACKGROUND", (0,0), (-1,0), colors.lightgrey),
        ("GRID", (0,0), (-1,-1), 0.5, colors.grey),
        ("ALIGN", (1,1), (1,-1), "RIGHT"),
    ]))

    method_text = (
        "Методика: поверхности Zдо и Zпосле приводятся к общей расчётной сетке с шагом S; "
        f"метод поверхности — {surf_desc}; агрегирование точек (для Grid): {agg_desc}. "
        f"Режим покрытия — {cover_desc}. "
        "Фактическая толщина снятого слоя: T=(Zдо−Zпосле)+; полезная до Hпр: Tпр=max(0, Zдо−max(Zпосле, Hпр)); "
        "перекоп: Tпер=min((Zдо−Zпосле)+, max(0, Hпр−Zпосле)). Объёмы — сумма по валидным ячейкам, умноженная на S²."
    )

    doc = SimpleDocTemplate(out_path, pagesize=A4, leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24)
    elems = [
        Paragraph("Отчёт по расчёту объёмов дноуглубления (две поверхности)", st_title),
        Spacer(1, 8),
        Paragraph(f"Дата: {datetime.now().strftime('%Y-%m-%d %H:%M')}", st_norm),
        Paragraph(f"Исходная модель: {os.path.basename(input_initial)}", st_norm),
        Paragraph(f"Повторная модель: {os.path.basename(input_final)}", st_norm),
        Paragraph(f"Метод поверхности: {surf_desc}; Покрытие: {cover_desc}; "
                  f"Агрегатор: {agg_desc if result.surface_mode=='grid' else '—'}", st_norm),
        Paragraph(f"Шаг сетки: {result.cell_size:.3f} м; Проектная отметка Hпр: {result.project_level:.3f} м", st_norm),
        Spacer(1, 8),
        tbl,
        Spacer(1, 8),
        Paragraph(method_text, st_norm),
    ]
    doc.build(elems)

# ------------ Отчёт: остаток по полигону ------------
def build_pdf_remainder(result,
                        input_model: str,
                        input_polygon: str,
                        out_path: str):
    _register_fonts()

    st_title = ParagraphStyle("ttl", fontName="DejaVuSans-Bold", fontSize=18, leading=22)
    st_norm  = ParagraphStyle("n",   fontName="DejaVuSans",      fontSize=10.5, leading=14)

    agg_desc = {
        "mean": "среднее по точкам в ячейке",
        "min":  "минимум (shoal) по точкам в ячейке",
        "p10":  "нижний перцентиль p10 по точкам в ячейке"
    }.get(result.agg_mode, "-")

    data = [
        ["Показатель", "Значение"],
        ["Площадь полигона (по сетке)", f"{result.area_polygon:,.2f} м²".replace(",", " ")],
        ["Объём остатка до Hпр", f"{result.volume_remainder:,.2f} м³".replace(",", " ")],
        ["Средняя толщина остатка", f"{result.avg_remainder_thickness:.3f} м"],
        ["Максимальная толщина остатка", f"{result.max_remainder_thickness:.3f} м"],
    ]
    tbl = Table(data, colWidths=[320, 180])
    tbl.setStyle(TableStyle([
        ("FONTNAME", (0,0), (-1,-1), "DejaVuSans"),
        ("BACKGROUND", (0,0), (-1,0), colors.lightgrey),
        ("GRID", (0,0), (-1,-1), 0.5, colors.grey),
        ("ALIGN", (1,1), (1,-1), "RIGHT"),
    ]))

    method_text = (
        "Методика расчёта остатка: исходная поверхность Z формируется в регулярной сетке с шагом S, "
        f"агрегатор ячейки — {agg_desc}. В пределах заданного полигона для каждой валидной ячейки вычисляется "
        "остаточная толщина Trem = max(0, Z − Hпр). Общий объём остатка равен сумме Trem по ячейкам, "
        "умноженной на площадь ячейки S². Площадь полигона указана по количеству валидных ячеек в его пределах. "
        "Полигон задаётся списком точек X;Y; замыкание полигона выполняется автоматически."
    )

    doc = SimpleDocTemplate(out_path, pagesize=A4, leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24)
    elems = [
        Paragraph("Отчёт: остаток выемки до проектной отметки (по полигону)", st_title),
        Spacer(1, 8),
        Paragraph(f"Дата: {datetime.now().strftime('%Y-%m-%d %H:%M')}", st_norm),
        Paragraph(f"Модель: {os.path.basename(input_model)}", st_norm),
        Paragraph(f"Полигон: {os.path.basename(input_polygon)}", st_norm),
        Paragraph(f"Шаг сетки: {result.cell_size:.3f} м; Проектная отметка Hпр: {result.project_level:.3f} м; "
                  f"Агрегатор: {agg_desc}", st_norm),
        Spacer(1, 8),
        tbl,
        Spacer(1, 8),
        Paragraph(method_text, st_norm),
    ]
    doc.build(elems)

# ------------ НОВОЕ: Отчёт разницы двух моделей в пределах полигона ------------
def build_pdf_diff_polygon(result,
                           input_initial: str,
                           input_final: str,
                           input_polygon: str,
                           out_path: str):
    """
    Таблица + методика. Без графики.
    """
    _register_fonts()

    st_title = ParagraphStyle("ttl", fontName="DejaVuSans-Bold", fontSize=18, leading=22)
    st_norm  = ParagraphStyle("n",   fontName="DejaVuSans",      fontSize=10.5, leading=14)

    agg_desc = {
        "mean": "среднее по точкам в ячейке",
        "min":  "минимум (shoal) по точкам в ячейке",
        "p10":  "нижний перцентиль p10 по точкам в ячейке"
    }.get(result.agg_mode, "-")

    data = [
        ["Показатель", "Значение"],
        ["Разница объёмов в пределах полигона", f"{result.volume_difference:,.2f} м³".replace(",", " ")],
        ["Площадь полигона (по сетке)", f"{result.area_polygon:,.2f} м²".replace(",", " ")],
        ["Средняя разница отметок (Z₀ − Z₁)", f"{result.mean_difference:.4f} м"],
        ["Шаг сетки", f"{result.cell_size:.3f} м"],
        ["Агрегатор", agg_desc],
    ]
    tbl = Table(data, colWidths=[320, 180])
    tbl.setStyle(TableStyle([
        ("FONTNAME", (0,0), (-1,-1), "DejaVuSans"),
        ("BACKGROUND", (0,0), (-1,0), colors.lightgrey),
        ("GRID", (0,0), (-1,-1), 0.5, colors.grey),
        ("ALIGN", (1,1), (1,-1), "RIGHT"),
    ]))

    method_text = (
        "Методика: обе модели приводятся к общей расчётной регулярной сетке с шагом S; в ячейках применяется "
        f"агрегирование по точкам («{agg_desc}»). Далее в пределах заданного полигона вычисляется разность отметок "
        "ΔZ = Z₀ − Z₁. Итоговая разница объёмов определяется как сумма по валидным ячейкам (ΔZ · S²). "
        "Знак сохраняется: участки с подъёмом грунта (Z₁ > Z₀) дают отрицательный вклад, участки со снятием (Z₀ > Z₁) — положительный. "
        "Площадь полигона определяется количеством валидных ячеек внутри него, умноженным на S². "
        "Полигон задаётся списком вершин X;Y; расчёт ведётся строго по сетке, без TIN."
    )

    doc = SimpleDocTemplate(out_path, pagesize=A4, leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24)
    elems = [
        Paragraph("Отчёт: разница двух моделей в пределах полигона (по сетке)", st_title),
        Spacer(1, 8),
        Paragraph(f"Дата: {datetime.now().strftime('%Y-%m-%d %H:%M')}", st_norm),
        Paragraph(f"Модель 1 (Z₀): {os.path.basename(input_initial)}", st_norm),
        Paragraph(f"Модель 2 (Z₁): {os.path.basename(input_final)}", st_norm),
        Paragraph(f"Полигон: {os.path.basename(input_polygon)}", st_norm),
        Spacer(1, 8),
        tbl,
        Spacer(1, 8),
        Paragraph(method_text, st_norm),
    ]
    doc.build(elems)
