"""InDesign ExtendScript that opens converted .idml files, tidies them and saves .indd files."""
from .about import APP_NAME, AUTHOR, COPYRIGHT, VERSION

FINISH_SCRIPT = f"""// {APP_NAME} {VERSION} - Finish in InDesign
// {COPYRIGHT}
// Developed by {AUTHOR}.
//
// What it does: opens one .idml file, or every .idml file in a folder, grows any text
// frame whose text does not fit, lists missing fonts, and saves an .indd next to each file.
// How to run: InDesign > Window > Utilities > Scripts, right-click "User" > Reveal in
// Explorer/Finder, copy this file there, then double-click it in the Scripts panel.
#target indesign
(function () {{
    var one = confirm("Convert ONE .idml file?\\n\\nYes = choose one file\\nNo = convert every .idml file in a folder");
    var files = [];
    if (one) {{
        var f = File.openDialog("Choose the .idml file", "*.idml", false);
        if (!f) return;
        files.push(f);
    }} else {{
        var folder = Folder.selectDialog("Choose the folder that holds the .idml files");
        if (!folder) return;
        files = folder.getFiles("*.idml");
        if (!files.length) {{ alert("No .idml files in that folder."); return; }}
    }}
    var prev = app.scriptPreferences.userInteractionLevel;
    app.scriptPreferences.userInteractionLevel = UserInteractionLevels.NEVER_INTERACT;
    var report = [];
    try {{
        for (var i = 0; i < files.length; i++) {{
            var file = files[i];
            try {{
                var doc = app.open(file, false);
                var fixedFrames = 0;
                var frames = doc.textFrames.everyItem().getElements();
                for (var k = 0; k < frames.length; k++) {{
                    try {{
                        if (frames[k].overflows) {{ frames[k].fit(FitOptions.FRAME_TO_CONTENT); fixedFrames++; }}
                    }} catch (e1) {{}}
                }}
                var missing = [];
                var fonts = doc.fonts.everyItem().getElements();
                for (var m = 0; m < fonts.length; m++) {{
                    if (fonts[m].status != FontStatus.INSTALLED) missing.push(fonts[m].name.replace("\\t", " "));
                }}
                var out = new File(file.fsName.replace(/\\.idml$/i, ".indd"));
                doc.save(out);
                doc.close(SaveOptions.NO);
                var line = decodeURI(file.name) + ": saved as .indd";
                if (fixedFrames) line += "; " + fixedFrames + " overflowing frame(s) enlarged";
                if (missing.length) line += "; missing fonts: " + missing.join(", ");
                report.push(line);
            }} catch (e) {{
                report.push(decodeURI(file.name) + ": FAILED - " + e.message);
            }}
        }}
    }} finally {{
        app.scriptPreferences.userInteractionLevel = prev;
    }}
    alert("{APP_NAME}\\n\\n" + report.join("\\n"));
}})();
"""
