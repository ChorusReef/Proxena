"""Build the public Firefox package and a standalone expression preview."""
import base64
import json
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile


root = Path(__file__).resolve().parent
extension = root / "extension"
output = root / "dist"
output.mkdir(exist_ok=True)


def source(name):
    return (extension / name).read_text(encoding="utf-8")


manifest = json.loads(source("manifest.json"))
archive = output / f"Proxena-Firefox-{manifest['version']}.zip"
files = [
    "manifest.json", "companion.css", "companion.html", "content.js",
    "expressions.js", "renderer.js", "settings.css", "settings.html", "settings.js",
    "assets/moiraine.png", "vendor/animator.js", "vendor/LICENSE.md",
]
with ZipFile(archive, "w", ZIP_DEFLATED) as package:
    for name in files:
        package.write(extension / name, name)

animator = re.sub(r"export\s*\{\s*SpriteAnimator\s*\};", "", source("vendor/animator.js"))
animator = re.sub(r"//# sourceMappingURL=.*", "", animator)
expressions = re.sub(r"^export ", "", source("expressions.js"), flags=re.MULTILINE)
renderer = re.sub(r"^import .*;\n", "", source("renderer.js"), flags=re.MULTILINE)
image = base64.b64encode((extension / "assets/moiraine.png").read_bytes()).decode("ascii")
renderer = renderer.replace("new URL('./assets/moiraine.png', import.meta.url).href",
                            json.dumps("data:image/png;base64," + image))
template = (root / "preview-template.html").read_text(encoding="utf-8")
preview = output / "Proxena-preview.html"
preview.write_text(template.replace("/* COMPANION_CSS */", source("companion.css"))
                   .replace("/* SPRITE_RUNTIME */", "\n".join((animator, expressions, renderer))),
                   encoding="utf-8")
print(f"Built {archive.name} and {preview.name} in {output}")
