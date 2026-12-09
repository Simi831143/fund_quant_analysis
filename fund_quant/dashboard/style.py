"""Editorial institutional visual design system for the M6 Research Workbench.

Zero external CDN dependencies (offline/Docker safe system CJK font stack + tabular lining numerals).
Palette: Warm pearl stone canvas (#F4F5F7), pure white cards, deep institutional navy (#0B1F3A),
financial sapphire accent (#1E56A0), muted vermilion (#C23B2B) & jade (#117A5B) domestic semantics.
"""
from __future__ import annotations

import html
from typing import Sequence

import streamlit as st

# Refined 5-fund comparison palette + neutral benchmark slate
BRAND_NAVY = "#0B1F3A"
BRAND_SAPPHIRE = "#1E56A0"
PALETTE: tuple[str, ...] = (
    "#1E56A0",  # Financial Sapphire
    "#C87D20",  # Burnished Gold
    "#117A5B",  # Muted Jade
    "#6D4C9E",  # Royal Iris
    "#B83B5E",  # Deep Burgundy
    "#6B7A90",  # Neutral Slate
)

# Domestic A-share / mutual fund convention: muted red = positive, muted green = negative
POS_COLOR = "#C23B2B"
NEG_COLOR = "#117A5B"
POS_BG = "#FDF2F0"
NEG_BG = "#ECF7F3"
DRAWDOWN_LINE = "#B83B3B"
DRAWDOWN_FILL = "rgba(184, 59, 59, 0.13)"
BENCHMARK_COLOR = "#7B8798"

ASSET_COLORS: dict[str, str] = {
    "股票": "#1E56A0",
    "债券": "#117A5B",
    "现金": "#C87D20",
    "其他": "#9AA5B4",
}

INDUSTRY_COLORS: tuple[str, ...] = (
    "#1E56A0", "#117A5B", "#C87D20", "#6D4C9E", "#B83B5E",
    "#2B7A9B", "#5E8C3A", "#C4622D", "#8291A5", "#4B6584",
    "#A67C52", "#6C7A89",
)

FONT_FAMILY = (
    "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'PingFang SC', "
    "'HarmonyOS Sans SC', 'Microsoft YaHei UI', 'Microsoft YaHei', "
    "'Noto Sans CJK SC', 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
)

NUM_FONT = (
    "'SF Pro Display', 'DIN Alternate', 'Inter', 'Segoe UI', "
    "'PingFang SC', 'Microsoft YaHei', sans-serif"
)

_CSS = f"""
<style>
/* ===== Base typography & canvas ===== */
html, body, [class*="css"], .stApp {{
    font-family: {FONT_FAMILY};
    background-color: #F4F5F7;
    color: #0F1B2D;
    -webkit-font-smoothing: antialiased;
}}

/* Hide bulky default Streamlit chrome (sidebar, deploy button, rainbow line) */
section[data-testid="stSidebar"],
div[data-testid="collapsedControl"],
button[data-testid="stExpandSidebarButton"],
div[data-testid="stDecoration"],
#MainMenu,
footer,
header[data-testid="stHeader"] {{
    display: none !important;
    visibility: hidden !important;
    height: 0 !important;
}}

/* Generous, full-bleed yet balanced studio container */
.block-container {{
    padding-top: 0.9rem !important;
    padding-bottom: 2.2rem !important;
    padding-left: 1.5rem !important;
    padding-right: 1.5rem !important;
    max-width: 1580px !important;
}}

/* Reduce vertical gaps slightly for crisp density */
[data-testid="stVerticalBlock"] {{
    gap: 0.65rem;
}}

/* Elevated bordered Streamlit containers -> clean white cards */
div[data-testid="stVerticalBlockBorderWrapper"] {{
    background: #FFFFFF;
    border: 1px solid rgba(15, 27, 45, 0.08) !important;
    border-radius: 14px !important;
    box-shadow: 0 1px 2px rgba(11, 31, 58, 0.03), 0 6px 18px rgba(11, 31, 58, 0.025) !important;
    padding: 0.9rem 1.05rem !important;
}}

/* ===== Top Brand Bar ===== */
.fq-brand {{
    display: flex;
    align-items: center;
    gap: 0.72rem;
    padding: 0.15rem 0;
}}
.fq-logo {{
    width: 34px;
    height: 34px;
    border-radius: 9px;
    background: linear-gradient(135deg, #0B1F3A 0%, #1E56A0 100%);
    color: #FFFFFF;
    display: flex;
    align-items: center;
    justify-content: center;
    font-weight: 800;
    font-size: 0.92rem;
    letter-spacing: -0.02em;
    box-shadow: 0 2px 6px rgba(11, 31, 58, 0.18);
    flex-shrink: 0;
}}
.fq-brand-title {{
    font-size: 1.04rem;
    font-weight: 700;
    color: #0B1F3A;
    line-height: 1.2;
    letter-spacing: -0.01em;
}}
.fq-brand-sub {{
    font-size: 0.72rem;
    color: #64748B;
    line-height: 1.2;
    margin-top: 1px;
}}
.fq-snap-pill {{
    display: inline-flex;
    align-items: center;
    gap: 0.35rem;
    background: #FFFFFF;
    border: 1px solid rgba(15, 27, 45, 0.09);
    border-radius: 999px;
    padding: 0.28rem 0.72rem;
    font-size: 0.74rem;
    color: #475569;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
}}
.fq-snap-dot {{
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: #117A5B;
    display: inline-block;
}}

/* ===== Editorial Fund / Page Hero ===== */
.fq-hero {{
    padding-bottom: 0.65rem;
    border-bottom: 1px solid #EEF1F5;
    margin-bottom: 0.35rem;
}}
.fq-hero-kicker {{
    font-size: 0.72rem;
    font-weight: 600;
    color: #1E56A0;
    letter-spacing: 0.04em;
    text-transform: uppercase;
    margin-bottom: 0.18rem;
}}
.fq-hero-title {{
    font-size: 1.32rem;
    font-weight: 750;
    color: #0B1F3A;
    margin: 0;
    line-height: 1.28;
    letter-spacing: -0.015em;
}}
.fq-hero-meta {{
    font-size: 0.80rem;
    color: #526071;
    margin: 0.26rem 0 0 0;
    line-height: 1.45;
}}
.fq-badge-row {{
    display: flex;
    flex-wrap: wrap;
    gap: 0.32rem;
    margin-top: 0.42rem;
}}
.fq-badge {{
    display: inline-flex;
    align-items: center;
    padding: 0.12rem 0.52rem;
    border-radius: 6px;
    font-size: 0.71rem;
    font-weight: 600;
    letter-spacing: 0.01em;
    border: 1px solid #E2E8F0;
    background: #F8FAFC;
    color: #334155;
    white-space: nowrap;
}}
.fq-badge-navy  {{ background: #0B1F3A; border-color: #0B1F3A; color: #FFFFFF; font-variant-numeric: tabular-nums; }}
.fq-badge-blue  {{ background: #EDF3FB; border-color: #C7DBF4; color: #174685; }}
.fq-badge-green {{ background: #ECF7F3; border-color: #B7E4D5; color: #0E6249; }}
.fq-badge-amber {{ background: #FEF6E7; border-color: #F6DCAA; color: #945B0B; }}
.fq-badge-red   {{ background: #FDF2F0; border-color: #F5C6BE; color: #A22C20; }}
.fq-badge-slate {{ background: #F1F4F8; border-color: #DCE3EC; color: #475569; }}

/* Standalone page header (used on Data Status & standalone pages) */
.fq-header {{
    background: linear-gradient(180deg, #FFFFFF 0%, #FAFBFD 100%);
    border: 1px solid rgba(15, 27, 45, 0.08);
    border-radius: 14px;
    padding: 1.0rem 1.25rem;
    box-shadow: 0 1px 3px rgba(11, 31, 58, 0.03);
    margin-bottom: 0.35rem;
}}
.fq-header h2 {{
    margin: 0 0 0.22rem 0;
    font-size: 1.28rem;
    font-weight: 750;
    color: #0B1F3A;
    letter-spacing: -0.015em;
}}
.fq-header .fq-sub {{
    color: #526071;
    font-size: 0.84rem;
    margin: 0;
}}
.fq-header code, .fq-footnote code {{
    background: #EEF2F7;
    color: #0B1F3A;
    padding: 0.08rem 0.34rem;
    border-radius: 5px;
    font-size: 0.78em;
}}

/* ===== Custom Responsive Editorial KPI Grid (ZERO ellipsis truncation!) ===== */
.fq-kpi-grid {{
    display: grid;
    gap: 0.55rem;
    margin: 0.3rem 0 0.55rem 0;
}}
.fq-kpi-grid.cols-3 {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }}
.fq-kpi-grid.cols-4 {{ grid-template-columns: repeat(4, minmax(0, 1fr)); }}
.fq-kpi-grid.cols-6 {{ grid-template-columns: repeat(6, minmax(0, 1fr)); }}
@media (max-width: 1180px) {{
    .fq-kpi-grid.cols-6 {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }}
    .fq-kpi-grid.cols-4 {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
}}
.fq-kpi {{
    background: #FAFBFD;
    border: 1px solid #EAEEF4;
    border-radius: 10px;
    padding: 0.62rem 0.78rem;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    min-height: 74px;
    transition: border-color 0.15s ease, background 0.15s ease;
}}
.fq-kpi:hover {{
    border-color: #CBD6E6;
    background: #FFFFFF;
}}
.fq-kpi-card-white {{
    background: #FFFFFF;
    border: 1px solid rgba(15, 27, 45, 0.08);
    box-shadow: 0 1px 2px rgba(11, 31, 58, 0.025);
    padding: 0.78rem 0.95rem;
    min-height: 84px;
}}
.fq-kpi-lbl {{
    font-size: 0.72rem;
    font-weight: 500;
    color: #64748B;
    line-height: 1.3;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.25rem;
}}
.fq-kpi-val {{
    font-family: {NUM_FONT};
    font-size: 1.24rem;
    font-weight: 700;
    color: #0B1F3A;
    font-variant-numeric: tabular-nums;
    line-height: 1.22;
    margin-top: 0.22rem;
    letter-spacing: -0.02em;
    word-break: keep-all;
}}
.fq-kpi-val.pos {{ color: #C23B2B; }}
.fq-kpi-val.neg {{ color: #117A5B; }}
.fq-kpi-val.accent {{ color: #1E56A0; }}
.fq-kpi-val.muted {{ color: #94A3B8; font-weight: 600; }}
.fq-kpi-sub {{
    font-size: 0.69rem;
    color: #7B8798;
    margin-top: 0.18rem;
    line-height: 1.25;
    font-variant-numeric: tabular-nums;
}}

/* ===== Comparison Dock & Fund Return Strip ===== */
.fq-dock-bar {{
    background: linear-gradient(90deg, #0B1F3A 0%, #153562 100%);
    color: #FFFFFF;
    border-radius: 10px;
    padding: 0.44rem 0.85rem;
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 0.78rem;
}}
.fq-cmp-cards {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(132px, 1fr));
    gap: 0.48rem;
    margin: 0.25rem 0 0.5rem 0;
}}
.fq-cmp-mini {{
    background: #FAFBFD;
    border: 1px solid #EAEEF4;
    border-radius: 9px;
    padding: 0.48rem 0.66rem;
    border-top-width: 3px;
}}
.fq-cmp-mini-name {{
    font-size: 0.72rem;
    color: #334155;
    font-weight: 600;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}}
.fq-cmp-mini-code {{
    font-size: 0.67rem;
    color: #7B8798;
    font-variant-numeric: tabular-nums;
}}
.fq-cmp-mini-ret {{
    font-family: {NUM_FONT};
    font-size: 1.05rem;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    margin-top: 0.15rem;
}}

/* Section title bar inside cards */
.fq-sec-title {{
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    margin: 0.55rem 0 0.2rem 0;
    padding-bottom: 0.22rem;
    border-bottom: 1px solid #F1F4F8;
}}
.fq-sec-title span.main {{
    font-size: 0.86rem;
    font-weight: 700;
    color: #0B1F3A;
}}
.fq-sec-title span.hint {{
    font-size: 0.72rem;
    color: #7B8798;
}}

/* Styled comparison matrix HTML table */
.fq-cmp-table-wrap {{
    overflow-x: auto;
    border: 1px solid #E6EBF2;
    border-radius: 10px;
    background: #FFFFFF;
}}
table.fq-cmp-table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 0.80rem;
    font-variant-numeric: tabular-nums;
}}
table.fq-cmp-table th {{
    background: #F6F8FB;
    color: #0B1F3A;
    font-weight: 700;
    text-align: right;
    padding: 0.56rem 0.72rem;
    border-bottom: 1px solid #DCE3EC;
    white-space: nowrap;
}}
table.fq-cmp-table th:first-child {{
    text-align: left;
    position: sticky;
    left: 0;
    background: #F6F8FB;
    z-index: 2;
    min-width: 132px;
}}
table.fq-cmp-table td {{
    padding: 0.44rem 0.72rem;
    border-bottom: 1px solid #F1F4F8;
    text-align: right;
    color: #1E293B;
    white-space: nowrap;
}}
table.fq-cmp-table td:first-child {{
    text-align: left;
    color: #526071;
    font-weight: 500;
    position: sticky;
    left: 0;
    background: #FFFFFF;
    z-index: 1;
}}
table.fq-cmp-table tr.sec-row td {{
    background: #F8FAFC;
    color: #1E56A0;
    font-weight: 700;
    font-size: 0.72rem;
    letter-spacing: 0.04em;
    padding: 0.34rem 0.72rem;
    text-align: left;
    border-top: 1px solid #E6EBF2;
    border-bottom: 1px solid #E6EBF2;
}}
table.fq-cmp-table tr:hover td {{
    background: #F9FBFD;
}}
table.fq-cmp-table td.best {{
    background: #EDF3FB;
    color: #0B1F3A;
    font-weight: 700;
}}
table.fq-cmp-table td.pos {{ color: #C23B2B; }}
table.fq-cmp-table td.neg {{ color: #117A5B; }}

/* Refine Streamlit native buttons, inputs, pills, tabs */
.stButton > button {{
    border-radius: 8px !important;
    font-weight: 600 !important;
    font-size: 0.80rem !important;
    transition: all 0.14s ease !important;
}}
.stButton > button[kind="primary"] {{
    background: #0B1F3A !important;
    border-color: #0B1F3A !important;
    color: #FFFFFF !important;
}}
.stButton > button[kind="primary"]:hover {{
    background: #1E56A0 !important;
    border-color: #1E56A0 !important;
}}
.stButton > button[kind="secondary"] {{
    background: #FFFFFF !important;
    border: 1px solid #D7DFEA !important;
    color: #1E293B !important;
}}
.stButton > button[kind="secondary"]:hover {{
    border-color: #1E56A0 !important;
    color: #1E56A0 !important;
    background: #F4F8FD !important;
}}
div[data-testid="stPopover"] > button {{
    border-radius: 8px !important;
    font-weight: 600 !important;
    font-size: 0.80rem !important;
    border: 1px solid #D7DFEA !important;
    background: #FFFFFF !important;
    color: #1E293B !important;
}}
div[data-testid="stPopover"] > button:hover {{
    border-color: #1E56A0 !important;
    color: #1E56A0 !important;
}}
/* Crisp compact pill & segmented-control buttons (zero clipping across 8 window options) */
div[data-testid="stButtonGroup"] button {{
    padding-left: 0.54rem !important;
    padding-right: 0.54rem !important;
    font-size: 0.77rem !important;
    white-space: nowrap !important;
}}
button[data-baseweb="tab"] {{
    font-weight: 600 !important;
    font-size: 0.83rem !important;
    color: #526071 !important;
    padding-top: 0.45rem !important;
    padding-bottom: 0.45rem !important;
}}
button[data-baseweb="tab"][aria-selected="true"] {{
    color: #0B1F3A !important;
}}
div[data-baseweb="tab-highlight"] {{
    background-color: #1E56A0 !important;
    height: 2.5px !important;
}}
div[data-testid="stDataFrame"] {{
    border: 1px solid #E6EBF2 !important;
    border-radius: 10px !important;
    overflow: hidden;
}}

/* Glossary card rows */
.fq-gloss-item {{
    padding: 0.36rem 0;
    border-bottom: 1px solid #F1F4F8;
    font-size: 0.79rem;
    line-height: 1.45;
}}
.fq-gloss-item:last-child {{ border-bottom: none; }}
.fq-gloss-item b {{ color: #0B1F3A; }}
.fq-gloss-item span {{ color: #526071; }}

/* Inline soft notice */
.fq-notice {{
    border-radius: 9px;
    padding: 0.48rem 0.78rem;
    font-size: 0.78rem;
    line-height: 1.45;
    margin: 0.25rem 0;
    border: 1px solid;
}}
.fq-notice-warn {{ background: #FEF6E7; border-color: #F6DCAA; color: #7C4A03; }}
.fq-notice-info {{ background: #EDF3FB; border-color: #C7DBF4; color: #174685; }}
.fq-notice-danger {{ background: #FDF2F0; border-color: #F5C6BE; color: #92271D; }}

/* Subtle footer */
.fq-footnote {{
    color: #7B8798;
    font-size: 0.73rem;
    text-align: center;
    padding-top: 0.9rem;
    margin-top: 1.0rem;
    border-top: 1px solid #E4E9F0;
}}
</style>
"""

GLOSSARY_ITEMS: tuple[tuple[str, str], ...] = (
    ("复权净值 (v2)", "把历史分红再投资、份额拆分全部还原后的真实净值曲线，衡量长期真实收益应看它，而不是单位净值。"),
    ("区间收益 / 年化收益", "区间收益是起止日总涨跌幅；年化收益把 1 年以上的收益折算为“平均每年赚多少”，便于跨时长对比。"),
    ("最大回撤", "选定区间内，从历史最高点买进到随后最低点卖出可能承受的最大亏损幅度（绝对值越小越稳）。"),
    ("年化波动率", "日涨跌幅剧烈程度的年化度量；数值越大，净值上下颠簸越明显。"),
    ("夏普比率", "每承受 1 份总波动换来的超额年化收益（扣除 Shibor 3M 无风险利率）；同类型基金对比时数值越高性价比越高。"),
    ("索提诺 / 卡玛比率", "类似夏普，但索提诺只惩罚“下跌波动”，卡玛用“最大回撤”作分母，更贴近投资者对亏损的体感。"),
    ("同类前 %", "在同类型（如偏股混合）且窗口完整的基金中按收益从高到低排名，数值越小越靠前（前 10% = 前十分之一）。"),
    ("Beta / Alpha", "对照固定参考指数（如沪深300/中债综合）：Beta 衡量随大盘起伏的弹性，Alpha 衡量剥离大盘后的超额年化收益。"),
    ("7 日年化收益率", "货币基金与短期理财债专属指标：将过去 7 天实际复利收益折算成年化水平，不计算回撤与夏普。"),
    ("综合年费率", "管理费 + 托管费 + 销售服务费（%/年），每日从基金资产中计提；未标注销售费的份额以“未含销售费”提示。"),
)


def inject_css() -> None:
    """Inject refined editorial design system CSS."""
    st.markdown(_CSS, unsafe_allow_html=True)


def render_brand_mark(title: str = "公募基金研究工作台", subtitle: str = "FinBase · 只读数据底座 · 无打分与推荐") -> None:
    st.markdown(
        f'<div class="fq-brand">'
        f'<div class="fq-logo">FB</div>'
        f'<div><div class="fq-brand-title">{html.escape(title)}</div>'
        f'<div class="fq-brand-sub">{html.escape(subtitle)}</div></div>'
        f'</div>',
        unsafe_allow_html=True,
    )


def render_snapshot_pill(snapshot_date: str | None) -> None:
    txt = f"快照 {snapshot_date} · v1/v2" if snapshot_date else "只读模式"
    st.markdown(
        f'<div style="display:flex;justify-content:flex-end;align-items:center;height:38px;">'
        f'<span class="fq-snap-pill"><span class="fq-snap-dot"></span>{html.escape(txt)}</span>'
        f'</div>',
        unsafe_allow_html=True,
    )


def render_glossary_popover() -> None:
    """Plain-language indicator dictionary for non-veteran investors."""
    with st.popover("指标词典", help="用大白话了解每个指标的含义（口径见 docs/metrics.md）"):
        st.markdown("**常用指标一分钟读懂**")
        rows_html = "".join(
            f'<div class="fq-gloss-item"><b>{html.escape(term)}</b>：<span>{html.escape(desc)}</span></div>'
            for term, desc in GLOSSARY_ITEMS
        )
        st.markdown(rows_html, unsafe_allow_html=True)
        st.caption("注：红涨绿跌遵循国内公募习惯；所有指标均为客观数学公式（docs/metrics.md），不含主观打分。")


def render_page_header(
    title: str,
    subtitle: str,
    badges: list[tuple[str, str]] | None = None,
    *,
    subtitle_html: bool = False,
) -> None:
    """Render a compact institutional-style header banner (HTML-escaped by default)."""
    safe_title = html.escape(str(title), quote=True)
    safe_sub = str(subtitle) if subtitle_html else html.escape(str(subtitle), quote=True)
    badge_html = ""
    if badges:
        spans = [
            f'<span class="fq-badge fq-badge-{html.escape(str(tone), quote=True)}">'
            f'{html.escape(str(label), quote=True)}</span>'
            for label, tone in badges
        ]
        badge_html = f'<div class="fq-badge-row">{"".join(spans)}</div>'
    st.markdown(
        f'<div class="fq-header"><h2>{safe_title}</h2><p class="fq-sub">{safe_sub}</p>{badge_html}</div>',
        unsafe_allow_html=True,
    )


def render_fund_hero(
    name: str,
    meta_text: str,
    badges: list[tuple[str, str]] | None = None,
    *,
    kicker: str = "",
) -> None:
    """Render sleek editorial fund detail header (all fields HTML-escaped)."""
    k_html = f'<div class="fq-hero-kicker">{html.escape(kicker, quote=True)}</div>' if kicker else ""
    b_html = ""
    if badges:
        spans = [
            f'<span class="fq-badge fq-badge-{html.escape(str(tone), quote=True)}">'
            f'{html.escape(str(label), quote=True)}</span>'
            for label, tone in badges
        ]
        b_html = f'<div class="fq-badge-row">{"".join(spans)}</div>'
    st.markdown(
        f'<div class="fq-hero">{k_html}'
        f'<h3 class="fq-hero-title">{html.escape(str(name), quote=True)}</h3>'
        f'<p class="fq-hero-meta">{html.escape(str(meta_text), quote=True)}</p>'
        f'{b_html}</div>',
        unsafe_allow_html=True,
    )


def render_kpi_grid(
    items: Sequence[dict],
    *,
    cols: int = 3,
    white_card: bool = False,
) -> None:
    """Render responsive CSS-Grid KPI cards that never truncate with forced ellipses.

    Each item dict accepts: `label`, `value`, optional `sub`, optional `tone`
    (`""` | `"pos"` | `"neg"` | `"accent"` | `"muted"`), optional `title` (hover tooltip).
    """
    col_cls = f"cols-{cols}" if cols in (3, 4, 6) else "cols-3"
    card_cls = "fq-kpi fq-kpi-card-white" if white_card else "fq-kpi"
    parts = []
    for it in items:
        lbl = html.escape(str(it.get("label", "")), quote=True)
        val = html.escape(str(it.get("value", "—")), quote=True)
        sub = it.get("sub")
        tone = str(it.get("tone", ""))
        if tone not in ("", "pos", "neg", "accent", "muted"):
            tone = ""
        tip = html.escape(str(it.get("title", "")), quote=True)
        title_attr = f' title="{tip}"' if tip else ""
        sub_html = f'<div class="fq-kpi-sub">{html.escape(str(sub), quote=True)}</div>' if sub else ""
        parts.append(
            f'<div class="{card_cls}"{title_attr}>'
            f'<div class="fq-kpi-lbl">{lbl}</div>'
            f'<div class="fq-kpi-val {tone}">{val}</div>'
            f'{sub_html}'
            f'</div>'
        )
    st.markdown(f'<div class="fq-kpi-grid {col_cls}">{"".join(parts)}</div>', unsafe_allow_html=True)


def render_section_title(title: str, hint: str = "") -> None:
    h_html = f'<span class="hint">{html.escape(str(hint), quote=True)}</span>' if hint else ""
    st.markdown(
        f'<div class="fq-sec-title"><span class="main">{html.escape(str(title), quote=True)}</span>{h_html}</div>',
        unsafe_allow_html=True,
    )


def render_notice(text: str, *, kind: str = "info") -> None:
    cls = kind if kind in ("info", "warn", "danger") else "info"
    st.markdown(
        f'<div class="fq-notice fq-notice-{cls}">{html.escape(str(text), quote=True)}</div>',
        unsafe_allow_html=True,
    )


def render_stage1_footnote(snapshot_date: str | None = None) -> None:
    """Render concise read-only Stage-1 methodology notice."""
    safe_snap = html.escape(str(snapshot_date), quote=True) if snapshot_date else None
    snap = (
        f" · 快照日 <code>{safe_snap}</code>（<code>calc_version='v1'</code> · 复权净值 <code>v2</code>）"
        if safe_snap
        else ""
    )
    st.markdown(
        f'<div class="fq-footnote">PostgreSQL <code>READ ONLY</code> 只读展示 · 零采集调用 · '
        f'仅呈现确定性数学计算与历史事实，不含选基、打分、预测或交易建议（口径见 <code>docs/metrics.md</code>）{snap}</div>',
        unsafe_allow_html=True,
    )
