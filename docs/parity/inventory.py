"""Alteryx Designer -> Velocity parity inventory, built from the Alteryx install itself.

Evidence sources (all shipped with Designer, nothing from memory):
  * help pages   bin/RuntimeData/HtmlAssets/help.alteryx.com/.../designer/tools/<cat>/<tool>.html
  * functions    .../designer/functions/*-functions.html
  * samples      Samples/en/02 Learn_one_tool_at_a_time/**  (one workflow per tool)
Velocity status is read from the repo: registry.ts tiles, backend handlers, yxmd importer.

    python docs/parity/inventory.py   ->  docs/parity/INVENTORY.md
"""
import glob
import html
import os
import re

AYX = os.environ.get("ALTERYX_HOME", os.path.expandvars(r"%LOCALAPPDATA%\Alteryx"))
HELP = os.path.join(AYX, r"bin\RuntimeData\HtmlAssets\help.alteryx.com\AlteryxCurrent\en\designer")
SAMPLES = os.path.join(AYX, r"Samples\en\02 Learn_one_tool_at_a_time")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# help-page slug -> Velocity toolId (only where Velocity has a tile for it).
VEL = {
    "browse-tool": "browse", "date-time-now-tool": "datetimenow", "directory-tool": "directory",
    "input-data-tool": "input", "output-data-tool": "output", "text-input-tool": "textinput",
    "auto-field-tool": "autofield", "create-samples-tool": "createsamples", "data-cleansing-tool": "cleanse",
    "date-filter-tool": "datefilter", "filter-tool": "filter", "formula-tool": "formula",
    "generate-rows-tool": "generate", "imputation-tool": "imputation", "multi-field-binning-tool": "binning",
    "multi-field-formula-tool": "multifield", "multi-row-formula-tool": "multirow",
    "oversample-field-tool": "oversample", "random---sample-tool": "randpct", "rank-tool": "rank",
    "record-id-tool": "recordid", "sample-tool": "sample", "select-records-tool": "selectrecords",
    "select-tool": "select", "sort-tool": "sort", "tile-tool": "tile", "unique-tool": "unique",
    "append-fields-tool": "appendfields", "find-replace-tool": "findreplace", "fuzzy-match-tool": "fuzzy",
    "join-multiple-tool": "joinmulti", "join-tool": "join", "make-group-tool": "makegroup", "union-tool": "union",
    "datetime-tool": "datetimeparse", "regex-tool": "regex", "text-to-columns-tool": "texttocols",
    "xml-parse-tool": "xmlparse", "json-parse-tool": "jsonparse",
    "arrange-tool": "arrange", "count-records-tool": "countrecords", "cross-tab-tool": "crosstab",
    "make-columns-tool": "makecolumns", "running-total-tool": "runningtotal", "summarize-tool": "summarize",
    "transpose-tool": "transpose", "weighted-average-tool": "weightedavg",
    "connect-in-db-tool": "indb.connect", "filter-in-db-tool": "indb.filter", "formula-in-db-tool": "indb.formula",
    "join-in-db-tool": "indb.join", "summarize-in-db-tool": "indb.summarize", "select-in-db-tool": "indb.select",
    "write-data-in-db-tool": "indb.write", "data-stream-out-tool": "indb.stream", "data-stream-in-tool": "indb.streamin",
    "sample-in-db-tool": "indb.sample", "union-in-db-tool": "indb.union",
    "table-tool": "table", "charting-tool": "chart", "interactive-chart-tool": "chart", "layout-tool": "layout",
    "render-tool": "render", "email-tool": "emailsend", "image-tool": "image", "report-text-tool": "textbox",
    "report-header-tool": "headerfooter", "report-footer-tool": "headerfooter",
    "comment-tool": "comment", "tool-container-tool": "container", "explorer-box-tool": "explorer",
    "create-points-tool": "createpoints", "distance-tool": "distance", "spatial-match-tool": "spatialmatch",
    "buffer-tool": "buffer", "spatial-info-tool": "spatialinfo", "trade-area-tool": "tradearea",
    "poly-build-tool": "polybuild", "poly-split-tool": "polysplit", "heat-map-tool": "heatgrid",
    "street-geocoder-tool": "geocoder",
    "field-info-tool": "fieldinfo", "dynamic-select-tool": "dynamicselect", "dynamic-rename-tool": "dynamicrename",
    "dynamic-replace-tool": "dynamicreplace", "detour-tool": "detour", "detour-end-tool": "detourend",
    "message-tool": "message", "test-tool": "test", "expect-equal-tool": "expectequal", "throttle-tool": "throttle",
    "blob-convert-tool": "blobconvert", "base64-encoder-tool": "base64", "block-until-done-tool": "blockuntildone",
    "dynamic-input-tool": "dynamicinput",
    "find-nearest-tool": "findnearest", "generalize-tool": "generalize", "smooth-tool": "smooth",
    "make-grid-tool": "makegrid", "spatial-process-tool": "spatialprocess", "blob-input-tool": "blobinput",
    "blob-output-tool": "bloboutput", "macro-input-tool": "macroinput", "macro-output-tool": "macrooutput",
    "browse-in-db-tool": "indb.browse", "transpose-in-db-tool": "indb.transpose",
    "python-tool": "python", "r-tool": "r", "run-command-tool": "runcommand", "download-tool": "download",
    "api-output-tool": "apioutput", "control-container-tool": "controlcontainer",
    "text-box-tool": "textboxui", "drop-down-tool": "dropdown", "action-tool": "action",
    "control-parameter-tool": "controlparam",
    "field-summary-tool": "fieldsummary", "frequency-table-tool": "frequency", "histogram-tool": "histogram",
    "scatterplot-tool": "scatterplot", "pearson-correlation-tool": "correlation",
    "spearman-correlation-tool": "correlation", "contingency-table-tool": "contingency",
    "distribution-analysis-tool": "distribution", "association-analysis-tool": "association",
    "linear-regression-tool": "linreg", "logistic-regression-tool": "logreg", "decision-tree-tool": "dtree",
    "forest-model-tool": "rforest", "boosted-model-tool": "gbm", "score-tool": "score",
    "lift-chart-tool": "liftchart", "cross-validation-tool": "crossval", "model-comparison-tool": "modelcompare",
    "ab-trend-tool": "abtrend", "ab-controls-tool": "abmatch", "ab-analysis-tool": "abanalysis",
    "ts-plot-tool": "tsplot", "ets-tool": "ets", "arima-tool": "arima", "ts-forecast-tool": "tsforecast",
    "ts-covariate-forecast-tool": "tscovariate", "ts-compare-tool": "tscompare",
    "sentiment-analysis": "sentiment", "named-entity-recognition": "ner",
    "block-until-done-tool": "blockuntildone", "dynamic-input-tool": "dynamicinput", "python-tool": "python",
    "google-sheets-input-tool": "gsheets", "amazon-s3-download-tool": "s3input", "amazon-s3-upload-tool": "s3output",
}

# Needs licensed reference data or a vendor account Velocity cannot ship.
EXTERNAL = re.compile(r"cass|geocoder|zip9|calgary|allocate|behavior|cluster-code|compare-behavior|"
                      r"detail-fields|^profile-|business-match|consumer-view|datarobot|auto-insights|server-api|license-api|"
                      r"gravity|automation-anywhere|uipath|power-automate|guzzler|non-overlapping-drivetime|"
                      r"cognitive-services|marketo|adobe|anaplan|tableau|salesforce|dynamics-crm|dataverse|"
                      r"servicenow|power-bi|bigquery|google-analytics|^box-|dropbox|onedrive|sharepoint|"
                      r"outlook-365|mongodb|azure-data-lake|google-drive|github")



def read(rel):
    return open(os.path.join(REPO, rel), encoding="utf8").read()


def velocity_state():
    reg = read("frontend/src/shared/registry.ts")
    tiles, runnable = set(), set()
    for part in re.split(r"toolId:\s*'velocity\.", reg)[1:]:
        tid = part.split("'")[0]
        tiles.add(tid)
        if re.search(r"runnable:\s*true", part.split("toolId")[0]):
            runnable.add(tid)
    backend = set()
    for fn in glob.glob(os.path.join(REPO, "backend/app/*.py")):
        backend |= set(re.findall(r'"velocity\.([a-z0-9_.]+)"', open(fn, encoding="utf8").read()))
    return tiles, runnable, backend


def samples():
    out = {}
    for f in glob.glob(os.path.join(SAMPLES, "**", "*.yx*"), recursive=True):
        out[re.sub(r"[^a-z0-9]", "", os.path.splitext(os.path.basename(f))[0].lower())] = os.path.relpath(f, AYX)
    return out


def tools_table():
    tiles, runnable, backend = velocity_state()
    smp = samples()
    rows, counts = [], {"engine": 0, "ui": 0, "missing": 0, "external": 0}
    # Designer's own "Designer Tools List" page is the authoritative tool roster.
    tools_dir = os.path.join(HELP, "tools")
    listing = open(os.path.join(tools_dir, "designer-tools-list.html"), encoding="utf8").read()
    seen = set()
    for href, name in re.findall(r'href="([^"#]+\.html)"[^>]*>(.*?)</a>', listing, re.S):
        if href.startswith(("http", "../")) or href in seen:
            continue
        seen.add(href)
        page = os.path.normpath(os.path.join(tools_dir, href))
        slug = os.path.splitext(os.path.basename(page))[0]
        cat = href.split("/")[0]
        vid = VEL.get(slug)
        if vid and vid in backend:
            st = "engine"
        elif vid and vid in tiles:
            st = "ui"
        elif EXTERNAL.search(slug):
            st = "external"
        else:
            st = "missing"
        counts[st] += 1
        key = re.sub(r"[^a-z0-9]", "", slug.replace("-tool", ""))
        sample = next((v for k, v in smp.items() if k == key or k.startswith(key)), "")
        name = html.unescape(re.sub(r"<[^>]+>", "", name)).strip()
        rows.append((cat, name, os.path.relpath(page, AYX), sample, vid or "", st))
    return rows, counts


def functions_table():
    vel = read("backend/app/vel.py") + read("backend/app/udfs.py")
    fe = read("frontend/src/shared/expr.ts")
    rows = []
    for page in sorted(glob.glob(os.path.join(HELP, "functions", "*functions.html"))):
        text = re.sub(r"<[^>]*>", "\n", open(page, encoding="utf8", errors="ignore").read())
        names = sorted({m for m in re.findall(r"^([A-Z][A-Za-z0-9_]+)\(", text, re.M)}, key=str.lower)
        for n in names:
            be = re.search(rf"[\"']{n}[\"']", vel, re.I) is not None
            fr = re.search(rf"\b{n}\b", fe, re.I) is not None
            rows.append((os.path.basename(page)[:-5], n, be, fr))
    seen, out = set(), []
    for r in rows:  # same function listed on two pages / two casings
        if r[1].lower() not in seen:
            seen.add(r[1].lower())
            out.append(r)
    return out


# Designer application features (menus, canvas, results, workflow settings, apps,
# macros, file types). Help page = evidence; status = hand audit of frontend/src.
APP_FEATURES = [
    # (area, feature, help page under designer/, status, Velocity note)
    ("File", "New / Open / Save workflow", "get-started/designer-user-interface/main-menus", "done", "MenuBar ⌘N/⌘O/⌘S"),
    ("File", "Open .yxmd / .yxmc (import)", "file-types-support/alteryx-file-types", "done", "ImportAlteryx + backend/app/yxmd.py"),
    ("File", "Export workflow package (.yxzp)", "workflows/workflow-management", "missing", ""),
    ("File", "Templates (save/open as template)", "workflows/templates", "done", "shared/autosave.ts (per browser)"),
    ("File", "Workflow groups", "get-started/designer-user-interface/main-menus", "missing", ""),
    ("File", "AutoRecover / autosave", "get-started/user-settings", "done", "shared/autosave.ts (per browser)"),
    ("File", "Print / print settings", "get-started/designer-user-interface/main-menus", "missing", ""),
    ("Edit", "Undo / Redo (32 steps)", "get-started/designer-user-interface/main-menus", "done", "shared/history.ts, ⌘Z/⌘Y"),
    ("Edit", "Cut / Copy / Paste tools", "get-started/designer-user-interface/main-menus", "done", "shared/history.ts, connections kept"),
    ("Edit", "Delete / Select all", "get-started/designer-user-interface/main-menus", "done", "MenuBar"),
    ("Edit", "Find and Replace in workflow (Ctrl+F / Ctrl+H)", "get-started/designer-user-interface/main-menus/find-and-replace", "done", "app/FindReplace.tsx"),
    ("View", "Tool palette with categories + favorites", "get-started/designer-user-interface", "done", "ToolRibbon"),
    ("View", "Global tool search", "get-started/designer-user-interface/search", "done", "CommandPalette ⌘K"),
    ("View", "Overview window (minimap)", "get-started/designer-user-interface/main-menus", "done", "CanvasView MiniMap"),
    ("View", "Configuration / Results windows toggle", "get-started/designer-user-interface/main-menus", "done", "MenuBar"),
    ("View", "Interface Designer window", "apps-and-macros/interface-designer-window", "missing", ""),
    ("View", "Recommended tool category", "get-started/designer-user-interface/recommended-tool-category", "missing", ""),
    ("View", "Dark mode", "get-started/user-settings/dark-mode", "done", "theme.ts"),
    ("Canvas", "Drag tools, connect anchors, zoom, fit", "workflows/build-workflows", "done", "React Flow canvas"),
    ("Canvas", "Tool containers (group, collapse, disable)", "tools/documentation/tool-container-tool", "done", "ToolNode caption checkbox + fold"),
    ("Canvas", "Comment / Explorer box", "tools/documentation/comment-tool", "partial", "Comment renders; Explorer Box tile only"),
    ("Canvas", "Tool annotations", "workflows/workflow-configuration", "done", "ToolNode annotation"),
    ("Canvas", "Disable a tool", "workflows/build-workflows", "done", "config.disabled"),
    ("Canvas", "Wireless connections", "workflows/workflow-configuration", "done", "edge.wireless; imported from .yxmd"),
    ("Canvas", "Align / distribute selected tools", "get-started/shortcuts-in-alteryx-designer", "done", "Edit menu"),
    ("Canvas", "Connection record counts while running", "workflows/workflow-configuration", "done", "telemetry rowCount"),
    ("Run", "Run workflow (Ctrl+R) / stop", "get-started/designer-user-interface/main-menus", "done", "store.run"),
    ("Run", "Run to selected tool", "workflows/build-workflows", "done", "runToNode"),
    ("Run", "Cache and Run Workflow", "workflows/workflow-optimization", "done", "cacheRun flag; test_cache_run.py"),
    ("Run", "Run via command line", "workflows/run-workflows-via-command-line", "missing", "API exists (/api/run/graph), no CLI"),
    ("Run", "Schedule workflows / manage schedules", "workflows/schedule-workflows", "missing", ""),
    ("Run", "Performance profiling per tool", "workflows/alteryx-amp-engine/performance-profiling-with-amp-engine", "done", "per-node telemetry"),
    ("Workflow Config", "Constants (engine + user constants)", "workflows/workflow-configuration", "done", "[User.X] in formulas, %User.X% in settings"),
    ("Workflow Config", "Runtime: global record limit", "workflows/workflow-configuration", "done", "engine.apply_settings"),
    ("Workflow Config", "Runtime: disable all Browse / all Output tools", "workflows/workflow-configuration", "done", "engine.apply_settings"),
    ("Workflow Config", "Runtime: cancel on error / conversion-error limit", "workflows/workflow-configuration", "partial", "cancel on error done; no conversion-error limit"),
    ("Workflow Config", "Runtime: time zone", "functions/datetime-functions", "partial", "VELOCITY_TZ env, not per workflow"),
    ("Workflow Config", "Meta Info (name, description, author)", "workflows/workflow-configuration", "done", "WorkflowConfig.tsx + .yxmd import"),
    ("Workflow Config", "Events (run command before / after run)", "workflows/workflow-configuration", "missing", ""),
    ("Workflow Config", "Canvas tab (layout direction, connection style)", "workflows/workflow-configuration", "missing", ""),
    ("Workflow Config", "Workflow dependencies window", "workflows/workflow-dependencies", "missing", ""),
    ("Workflow Config", "Lock workflow", "workflows/workflow-management/lock-your-workflow", "missing", ""),
    ("Workflow Config", "Compare workflows", "workflows/compare-workflows", "missing", ""),
    ("Results", "Data grid with types", "workflows/results-window", "done", "DataGrid"),
    ("Results", "Sort / filter / search rows in results", "workflows/results-window/results-window-data-manipulations", "done", "DataGrid + gridOps.ts"),
    ("Results", "Cell viewer, copy cells / rows with headers", "workflows/results-window/results-window-data-manipulations", "done", "DataGrid cell viewer, TSV copy"),
    ("Results", "Data profile per column", "workflows/results-window", "done", "ProfileView"),
    ("Results", "Messages (info / warnings / errors, per tool)", "workflows/results-window", "done", "MessagesView"),
    ("Results", "Export results (csv/json/xlsx)", "workflows/results-window", "done", "File menu: CSV, JSON, Excel"),
    ("Apps", "Analytic apps (.yxwz): run app UI from Interface tools", "apps-and-macros/analytic-apps", "missing", ""),
    ("Apps", "Interface Designer: Test view, layout, conditions", "apps-and-macros/interface-designer-window", "missing", ""),
    ("Apps", "Debug app", "apps-and-macros/debug-workflow", "missing", ""),
    ("Macros", "Standard macro (.yxmc) — run", "apps-and-macros/macros", "done", "backend/app/macros.py"),
    ("Macros", "Batch macro (control parameter, grouping)", "apps-and-macros/macros/batch-macro", "done", "macros.py batch expansion"),
    ("Macros", "Iterative macro", "apps-and-macros/macros/iterative-macro", "missing", ""),
    ("Macros", "Location optimizer macro", "apps-and-macros/macros/location-optimizer-macro", "missing", ""),
    ("Macros", "Author macros in the canvas (Macro Input/Output)", "apps-and-macros/macros", "missing", "import only"),
    ("Macros", "Update missing macros", "apps-and-macros/macros/update-missing-macros", "partial", "import asks for .yxmc"),
    ("Files", "Read .yxdb", "file-types-support/alteryx-file-types", "done", "app/yxdb.py — 109/109 files = Alteryx reader"),
    ("Files", "Write .yxdb", "file-types-support/alteryx-file-types", "partial", "Alteryx reads 66/66 back; spatial fields not yet"),
    ("Files", "Zip / gzip inputs", "file-types-support/zip-file-support", "done", "main._unwrap_archive; test_archive_input.py"),
    ("Files", "Flat (fixed-width) files", "file-types-support/flat--ascii--files", "done", "velocity.fixedwidth"),
    ("Files", "Code pages", "get-started/user-settings/code-pages", "partial", "ConvertTo/FromCodePage; not on Input"),
    ("Settings", "User settings (defaults, canvas, layout)", "get-started/user-settings", "partial", "theme only"),
    ("Settings", "Keyboard shortcuts (full Designer set)", "get-started/shortcuts-in-alteryx-designer", "partial", "⌘N/O/S/D/K/↵, Del, ⌘A, zoom"),
    ("Connections", "Data connection manager (saved connections)", "connection-setup/manage-data-connections", "partial", "DatabaseConnect per tool"),
    ("Connections", "In-DB connections", "connection-setup/manage-in-database-connections", "partial", "InDbSource"),
]

LABEL = {"engine":"✅ runs on engine", "ui": "🟡 tile only (no engine)", "missing": "❌ missing",
         "external": "⛔ needs licensed data / vendor account"}

if __name__ == "__main__":
    tools, counts = tools_table()
    funcs = functions_table()
    L = ["# Alteryx Designer → Velocity parity inventory", "",
         f"Generated by `docs/parity/inventory.py` from the Alteryx install at `{AYX}` "
         "(help pages + one-tool sample workflows shipped with Designer). Re-run it to refresh.", "",
         "## Tools", "",
         f"**{len(tools)} tools** — " + ", ".join(f"{LABEL[k]}: {v}" for k, v in counts.items()), "",
         "| Category | Alteryx tool | Evidence (help page) | Alteryx sample | Velocity | Status |",
         "|---|---|---|---|---|---|"]
    L += [f"| {c} | {t} | `{e}` | {'`'+s+'`' if s else ''} | {v} | {LABEL[st]} |" for c, t, e, s, v, st in tools]
    be = sum(r[2] for r in funcs)
    fr = sum(r[3] for r in funcs)
    L += ["", "## Formula functions", "",
          f"**{len(funcs)} functions** — engine (DuckDB) supports {be}, browser engine supports {fr}.", "",
          "| Group | Function | Engine | Browser |", "|---|---|---|---|"]
    L += [f"| {g} | `{n}` | {'✅' if b else '❌'} | {'✅' if f else '❌'} |" for g, n, b, f in funcs]
    app = {s: sum(1 for r in APP_FEATURES if r[3] == s) for s in ("done", "partial", "missing")}
    mark = {"done": "✅ done", "partial": "🟡 partial", "missing": "❌ missing"}
    L += ["", "## Designer application features", "",
          f"**{len(APP_FEATURES)} features** — " + ", ".join(f"{mark[k]}: {v}" for k, v in app.items()) +
          ". Status is a hand audit of `frontend/src`; evidence is the Designer help page.", "",
          "| Area | Feature | Evidence (help page) | Status | Velocity |", "|---|---|---|---|---|"]
    L += [f"| {a} | {f} | `designer/{e}.html` | {mark[s]} | {n} |" for a, f, e, s, n in APP_FEATURES]
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "INVENTORY.md")
    open(out, "w", encoding="utf8").write("\n".join(L) + "\n")
    print(out, counts, f"functions {len(funcs)} engine={be} browser={fr}")
