"""
Dashboard palette, defined once: two quiet colours (oat, emerald) and one loud one (coral).
Coral is only for highlighted values: peak hours, faults/alerts, the forecast line, over-used stations.
Keep .streamlit/config.toml (repo root and project copy) in step with these values; a test checks it.

WCAG contrast (checked in tests/test_dwh.py):
  TEXT on OAT 13.5:1, on CARD 12.4:1 | TEXT2 6.0 / 5.5 | MUTED_TEXT 5.2 / 4.7     (AA body text >= 4.5)
  EMERALD on OAT 4.7:1 (links, selected controls) | CORAL on OAT 3.4:1: graphics only, never text (>= 3)
"""
import plotly.graph_objects as go
import plotly.io as pio

OAT        = "#F7F4F0"    # base background
CARD       = "#EFEAE2"    # cards, sidebar, secondary background
CARD_HOVER = "#E6DFD4"
EMERALD    = "#1A7B6B"    # primary: default series, selected controls
EMERALD_DK = "#135E52"    # darker emerald for a second series / emphasis
EMERALD_LT = "#8CC2B6"    # light emerald for secondary series
EMERALD_XL = "#C9E2DB"    # very light emerald (background bars)
CORAL      = "#E4572E"    # the loud one, used sparingly
TEXT       = "#1F2A27"    # near-black with a green tint
TEXT2      = "#52605B"    # captions, labels
MUTED_TEXT = "#5C6A65"    # footer, tick labels, smallest text
GREYGREEN  = "#8A9A93"    # neutral data (baselines, inactive)
GRID       = "#D9DFDA"    # gridlines and hairlines
HAIR       = "rgba(31,42,39,0.10)"
FONT       = "IBM Plex Sans, system-ui, sans-serif"

SEQ = [[0.0, OAT], [1.0, EMERALD]]                 # heatmaps: oat -> emerald
MAP_SEQ = [[0.0, EMERALD_XL], [1.0, EMERALD_DK]]   # map dots: never oat, which would vanish on the light basemap
MAP_STYLE = "carto-positron"                       # light basemap


def contrast(a, b):
    """WCAG 2 contrast ratio of two #RRGGBB colours."""
    def lum(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def register_plotly_template(name="ev"):
    """One Plotly template for every chart (charts are drawn with theme=None so Streamlit does not restyle them)."""
    axis = dict(gridcolor=GRID, zerolinecolor=GRID, linecolor=GRID, tickfont=dict(color=MUTED_TEXT),
                automargin=True, title=dict(standoff=12, font=dict(size=12, color=TEXT2)))
    pio.templates[name] = go.layout.Template(layout=dict(
        font=dict(family=FONT, color=TEXT2, size=12),
        paper_bgcolor=OAT, plot_bgcolor=OAT,
        colorway=[EMERALD, EMERALD_LT, GREYGREEN, EMERALD_DK, EMERALD_XL],   # no coral: highlights only
        colorscale=dict(sequential=SEQ, sequentialminus=SEQ),
        title=dict(x=0, font=dict(size=14, color=TEXT)),
        xaxis=axis, yaxis=axis,
        # horizontal legend above the plot: a side legend took ~40% of the width on a phone
        legend=dict(font=dict(color=TEXT2), orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        hoverlabel=dict(bgcolor="#FFFFFF", bordercolor=GRID, font=dict(color=TEXT)),
    ))
    pio.templates.default = name
    return name
