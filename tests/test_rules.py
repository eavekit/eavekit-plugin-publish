"""每个插件都要过的，一般不用改。"""

import ast
import json
import re
import tomllib
from importlib.metadata import entry_points
from pathlib import Path

from eavekit import Kit, check

from eavekit_publish import Publish
from eavekit_publish.diff import diff

ROOT = Path(__file__).parent.parent


def test_easy_to_maintain(kit):
    assert [p for p in check.problems(kit) if not p.startswith("safe：")] == []


def test_same_version_everywhere():
    here = Publish.version
    assert tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"] == f"{here}+eave"
    assert json.loads((ROOT / "web/package.json").read_text("utf-8"))["version"] == here
    assert f"protocol: '{Publish.protocol}'" in (ROOT / "web/index.js").read_text("utf-8")


def test_changelog():
    """最新一段就是当前版本，每个版本都有更新内容、升级和回退三项。发布说明直接取这里的文字。"""
    parts = re.split(r"^## +", (ROOT / "CHANGELOG.md").read_text("utf-8"), flags=re.M)[1:]
    assert re.match(rf"{re.escape(Publish.version)} - (\d{{4}}-\d{{2}}-\d{{2}}|未发布)\n", parts[0])
    for part in parts:
        assert re.findall(r"^\*\*(.+)\*\*$", part, re.M) == ["更新内容", "升级", "回退"], part.splitlines()[0]


def test_web_package_has_every_file():
    """源码里跑测试发现不了漏掉的：用到的每个文件都要写进 files，不然装上后打不了包。页面只能引用站点给的两个包。"""
    told, used = json.loads((ROOT / "web/package.json").read_text("utf-8")), set()
    todo = [x.removeprefix("./") for x in told["exports"].values()]
    while todo:
        if (name := todo.pop()) not in used:
            used.add(name)
            code = (ROOT / "web" / name).read_text("utf-8")
            todo += re.findall(r"""['"]\./([^'"]+)['"]""", code)
            assert set(re.findall(r"""from ['"]([^.'"][^'"]*)['"]""", code)) <= {"vue", "eavekit-web", "eavekit-web/i18n.js"}
    assert {x.partition("/")[0] for x in used} == set(told["files"]) and "page.js" in used


def test_says_what_it_needs():
    """后台安装和打包时不运行代码就要读得到，所以这几样都得直接写成文字。"""
    code = ast.parse((ROOT / "eavekit_publish/__init__.py").read_text("utf-8")).body
    (body,) = [c.body for c in code if isinstance(c, ast.ClassDef) and c.name == "Publish"]
    told = {a.targets[0].id: a.value for a in body if isinstance(a, ast.Assign)}
    assert ast.literal_eval(told["project"]) == "eavekit/eavekit-plugin-publish"
    assert all(ast.literal_eval(told[k]) for k in ("depends", "suggests", "essential") if k in told)


def test_can_be_made_without_arguments():
    """以后要能在后台安装，创建时不能要参数。站点非传不可的，删掉这条，并在说明里写清楚。"""
    assert Publish().name == "publish"


def test_can_be_found():
    """后台安装靠安装包里的入口点找到插件类。"""
    here = [e for e in entry_points(group="eavekit.plugins") if e.name == Publish.name]
    assert [e.load() for e in here] == [Publish]


def test_upgrade_twice_and_stop_twice(kit, site):
    kit.prepare()
    kit.check()
    kit.stop()
    kit.start()
    again = Kit(site, kit.plugins, replace=kit.replace)
    assert again.pending() == []


def test_diff_hides_every_way_to_write_a_password():
    for a, b in [
        ("Password: 秘密一", "Password: 秘密二"), ('"password " : 秘密一', "password: '秘密二'"), ("password:\n  - 秘密一", "password:\n- 秘密二"),
        ("password: |\n  秘密一\n\n  秘密三", "password: x"),
        ("&k password: 秘密一", "? password\n: 秘密二"), ("{ title: 甲, password: 秘密一 }", "{ title: 甲, password: 秘密二 }"),
    ]:
        lines = diff(f"title: 甲\n{a}\ntags: 乙\n", f"title: 甲\n{b}\ntags: 丙\n")
        assert "秘密" not in str(lines) and ["a", "tags: 丙"] in lines and ["d", "tags: 乙"] in lines


def test_diff_hides_all_of_them():
    """写作、明瓦、自动上线脚本都跑同一份写法。"""
    for text in (h["text"].replace("不能外传", "") for h in json.loads((Path(__file__).parent / "heads.json").read_text("utf-8"))):
        for a, b in ((text, text.replace("秘密", "秘密改")), (text, text.replace("tags: 乙", "tags: 丙")), (text, ""), ("", text)):
            assert "秘密" not in str(diff(a, b)), text


def test_diff_follows_a_password_to_other_lines():
    """引号没关、键名折成几行、用代号引到别处的，写着密码的每一行都盖住，别的行照常。"""
    for head in (
        'password: "前\n秘密: 一\n秘密二"', "password: '前\n秘密''\n秘密: 二'", '"pass\\\n  word": 秘密', '? "pass\\\n  word"\n: 秘密',
        "x: &a 秘密\npassword: *a", "x: &k password\n*k : 秘密",
    ):
        a = f"---\ntitle: 甲\n{head}\ntags: 乙\n---\n正文\n"
        for b in (a.replace("秘密", "秘密改"), a.replace("正文", "新的"), ""):
            assert "秘密" not in str(diff(a, b)) + str(diff(b, a)), head
        assert ["a", "tags: 丙"] in diff(a, a.replace("乙", "丙")), head
    old = "---\ntitle: it's *甲* & 乙\npassword: 秘密\n---\n"
    assert ["g", "title: it's *甲* & 乙"] in diff(old, old.replace("秘密", "秘密改"))


def test_diff_leaves_the_body_alone():
    old = "---\ntitle: 甲\n---\n正文\n"
    lines = diff(old, old + "\npassword:\n\n- 又一行\n")
    assert ["a", "password:"] in lines and ["a", "- 又一行"] in lines
