"""Web paths given on the command line reach the page as written, also from Git Bash on Windows (round-10 review #1).

Git Bash (MSYS), which Claude Code uses for its Bash tool on Windows, rewrites every argument that starts with / into
a path on the computer before it starts python.exe: the documented --poster /media/acme-logo.png arrived as
C:/Program Files/Git/media/acme-logo.png and went into the HTML. The scripts turn a value under Git's own folder back
into the web path and refuse any other path on the computer with a plain message. The last tests run the skills'
documented commands through Git Bash itself, on Windows."""
import os
import shutil
import subprocess
import sys

import pytest

import media_samples as media
from conftest import SCRIPTS, SKILLS, load, script_env

em = load("embed_snippet")
lw = load("logo_wall")
GIT = "C:/Program Files/Git/"


def win(path):
    """The path written the Windows way, with backslashes."""
    return path.replace("/", chr(92))


@pytest.fixture(params=["embed_snippet", "logo_wall"])
def script(request, monkeypatch):
    mod = em if request.param == "embed_snippet" else lw
    monkeypatch.setattr(mod, "GIT_BASH_REWRITES", True)  # as on Windows, where Git Bash rewrites arguments
    monkeypatch.setattr(mod, "_msys_roots", lambda: [GIT])
    # Git for Windows' mount table: its folder on /, its usr/bin on /bin as well
    monkeypatch.setattr(mod, "_msys_mounts", lambda: [(GIT, "/"), (GIT + "usr/bin", "/bin"), ("C:", "/c")])
    return mod


@pytest.mark.parametrize("value", [None, "/media/acme-logo.png", "/logos", "https://cdn.example.com/logos", "logos",
                                   "//cdn.example.com/x.png", "./media/x.png"])
def test_a_web_path_as_written_is_kept(script, value):
    assert script.web_path_arg(value, "--src-prefix") == (value, None)


@pytest.mark.parametrize("value,expect", [
    ("C:/Program Files/Git/media/acme-logo.png", "/media/acme-logo.png"),
    (win("C:/Program Files/Git/logos"), "/logos"),
    ("c:/program files/git/logos", "/logos"),
    ("C:/Program Files/Git/", "/"),
    ("C:/Program Files/Git/usr/media/x.png", "/usr/media/x.png"),
])
def test_a_web_path_git_bash_rewrote_is_turned_back(script, value, expect):
    fixed, note = script.web_path_arg(value, "--poster")
    assert fixed == expect and value in note and expect in note and "Git Bash" in note, note


@pytest.mark.parametrize("value", ["C:/Users/me/AppData/Local/Temp/logos", "D:/site/logos", win("C:/logos"), "C:/Program Files/Gitx/a"])
def test_any_other_path_on_the_computer_is_refused_plainly(script, value):
    with pytest.raises(ValueError) as e:
        script.web_path_arg(value, "--src-prefix")
    assert value in str(e.value) and "MSYS_NO_PATHCONV=1" in str(e.value) and "web path" in str(e.value)


@pytest.mark.parametrize("value", [GIT + "usr/bin/logos", GIT + "usr/bin", win(GIT + "usr/bin/media/a.png"),
                                   GIT.lower() + "usr/bin/x"])
def test_a_value_under_a_folder_git_bash_shows_twice_is_refused(script, value):
    """Git Bash shows usr/bin at /bin too: /bin/logos and /usr/bin/logos both arrive as .../usr/bin/logos, so which
    one was written cannot be told."""
    with pytest.raises(ValueError) as e:
        script.web_path_arg(value, "--src-prefix")
    assert "MSYS_NO_PATHCONV=1" in str(e.value) and "/bin" in str(e.value) and value in str(e.value), str(e.value)


@pytest.mark.parametrize("value,expect", [(GIT + "usr/binx/logos", "/usr/binx/logos"), (GIT + "usr/share/x", "/usr/share/x"),
                                          (GIT + "bin/logos", "/bin/logos")])
def test_a_folder_beside_a_twice_shown_one_is_turned_back(script, value, expect):
    assert script.web_path_arg(value, "--src-prefix")[0] == expect


def test_every_folder_the_mount_table_shows_twice_is_refused(monkeypatch):
    for mod in (em, lw):
        monkeypatch.setattr(mod, "GIT_BASH_REWRITES", True)  # as on Windows, where Git Bash rewrites arguments
        monkeypatch.setattr(mod, "_msys_roots", lambda: [GIT])
        monkeypatch.setattr(mod, "_msys_mounts", lambda: [(GIT, "/"), (GIT + "usr/bin", "/bin"), (GIT + "usr/lib", "/lib"),
                                                          (GIT + "usr/share", "/usr/share"),  # at its own place: once
                                                          ("C:/Users/me/AppData/Local/Temp", "/tmp")])
        assert mod.web_path_arg(GIT + "usr/share/logos", "--src-prefix")[0] == "/usr/share/logos"
        for value in (GIT + "usr/lib/logos", GIT + "usr/bin/logos"):
            with pytest.raises(ValueError):
                mod.web_path_arg(value, "--src-prefix")
        assert mod.web_path_arg(GIT + "usr/libx/logos", "--src-prefix")[0] == "/usr/libx/logos"
        monkeypatch.setattr(mod, "_msys_mounts", lambda: [])  # no mount table to read: Git for Windows' own /bin
        with pytest.raises(ValueError):
            mod.web_path_arg(GIT + "usr/bin/logos", "--src-prefix")
        assert mod.web_path_arg(GIT + "usr/lib/logos", "--src-prefix")[0] == "/usr/lib/logos"


def test_the_mount_table_is_read_from_git_bash_s_own_mount(monkeypatch):
    for mod in (em, lw):
        monkeypatch.setattr(mod.shutil, "which", lambda name: "C:/Git/usr/bin/cygpath.exe" if name == "cygpath" else None)
        monkeypatch.setattr(mod.os.path, "isfile", lambda path: path.replace(chr(92), "/") == "C:/Git/usr/bin/mount.exe")
        seen = []

        class Done:
            stdout = ("C:/Program Files/Git on / type ntfs (binary,noacl,auto)\n"
                      "C:/Program Files/Git/usr/bin on /bin type ntfs (binary,noacl,auto)\n"
                      "C: on /c type ntfs (binary,noacl,posix=0,user,noumount,auto)\n")

        def ran(cmd, **kw):
            seen.append(cmd)
            return Done()

        monkeypatch.setattr(mod.subprocess, "run", ran)
        assert mod._msys_mounts() == [("C:/Program Files/Git", "/"), ("C:/Program Files/Git/usr/bin", "/bin"), ("C:", "/c")]
        assert seen[-1][0].replace(chr(92), "/") == "C:/Git/usr/bin/mount.exe"  # never a mount.exe of Windows' own
        monkeypatch.setattr(mod.shutil, "which", lambda name: None)
        assert mod._msys_mounts() == []


@pytest.mark.parametrize("value", [GIT + "media/acme-logo.png", "D:/site/logos", GIT + "usr/bin/logos", win("C:/logos")])
def test_off_windows_a_value_is_kept_as_given(script, monkeypatch, value):
    """Git Bash rewrites arguments only on Windows: on Linux and macOS a value is the user's own, kept as given."""
    monkeypatch.setattr(script, "GIT_BASH_REWRITES", False)
    assert script.web_path_arg(value, "--src-prefix") == (value, None)


def test_git_bash_rewrites_only_on_windows():
    for mod in (em, lw):
        assert mod.GIT_BASH_REWRITES is (os.name == "nt")


def test_exepath_is_read_as_a_windows_path_on_any_os(monkeypatch):
    """$EXEPATH is a Windows path, with backslashes, whatever reads it: its folder is found with Windows rules."""
    import posixpath
    for mod in (em, lw):
        monkeypatch.setattr(mod.shutil, "which", lambda name: None)
        monkeypatch.setattr(mod.os, "path", posixpath)  # as on Linux and macOS
        monkeypatch.setenv("EXEPATH", win("D:/PortableGit/bin"))
        roots = mod._msys_roots()
        monkeypatch.undo()
        assert roots[0] == "D:/PortableGit/" and "/" not in roots, roots


def test_git_s_folder_is_found_from_cygpath_then_exepath_then_the_usual_installs(monkeypatch):
    for mod in (em, lw):
        monkeypatch.setattr(mod.shutil, "which", lambda name: "C:/Git/usr/bin/cygpath.exe" if name == "cygpath" else None)

        class Done:
            stdout = "E:/Tools/Git/\n"

        monkeypatch.setattr(mod.subprocess, "run", lambda *a, **k: Done())
        monkeypatch.setenv("EXEPATH", win("D:/PortableGit/bin"))
        monkeypatch.setenv("ProgramFiles", win("C:/Program Files"))
        roots = mod._msys_roots()
        assert roots[:2] == ["E:/Tools/Git/", "D:/PortableGit/"] and "C:/Program Files/Git/" in roots, roots
        monkeypatch.setattr(mod.shutil, "which", lambda name: None)
        assert mod._msys_roots()[0] == "D:/PortableGit/"


@pytest.mark.skipif(os.name != "nt", reason="Git Bash rewrites arguments only on Windows")
def test_the_commands_turn_back_or_refuse_a_rewritten_value(run, tmp_path):
    (tmp_path / "public" / "media").mkdir(parents=True)
    (tmp_path / "public" / "media" / "acme-logo-16x9.mp4").write_bytes(media.MP4)
    (tmp_path / "wide.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 100"/>', encoding="utf-8")
    env = {"EXEPATH": win("C:/Program Files/Git/bin"), "PATH": ""}  # Git Bash sets EXEPATH; no cygpath on PATH here
    r = run("embed_snippet", "public/media/acme-logo-16x9.mp4", "--poster", GIT + "media/acme-logo.png", env_extra=env)
    assert r.code == 0 and 'poster=\\"/media/acme-logo.png\\"' in r.out and "Git Bash" in r.err, (r.out, r.err)
    r = run("embed_snippet", "public/media/acme-logo-16x9.mp4", "--src-prefix", GIT + "assets", env_extra=env)
    assert r.code == 0 and 'src=\\"/assets/acme-logo-16x9.mp4\\"' in r.out, r.out
    r = run("logo_wall", "wide.svg", "--src-prefix", GIT + "logos", env_extra=env)
    assert r.code == 0 and 'src="/logos/wide.svg"' in r.out and "Git Bash" in r.err, (r.out, r.err)
    for name, args in (("embed_snippet", ["public/media/acme-logo-16x9.mp4", "--poster", "D:/media/a.png"]),
                       ("logo_wall", ["wide.svg", "--src-prefix", "D:/logos"])):
        r = run(name, *args, env_extra=env)
        assert r.code == 2 and r.out == "" and "MSYS_NO_PATHCONV=1" in r.err and "Traceback" not in r.err, r.err


def test_each_skill_tells_git_bash_users_how_to_pass_a_web_path():
    for skill in ("3d-logo-animation", "company-logo-finder"):
        with open(os.path.join(SKILLS, skill, "SKILL.md"), encoding="utf-8") as fh:
            text = fh.read()
        assert "MSYS_NO_PATHCONV=1" in text and "Git Bash" in text, skill


# ---------------------------------------------------------------- the documented commands, through Git Bash itself

def _git_bash():
    """Git for Windows' bash.exe (never the WSL bash in System32), or None."""
    if os.name != "nt":
        return None
    candidates = []
    if os.environ.get("EXEPATH"):
        candidates.append(os.path.join(os.environ["EXEPATH"], "bash.exe"))
    git = shutil.which("git")
    if git:
        candidates.append(os.path.join(os.path.dirname(os.path.dirname(git)), "bin", "bash.exe"))
    for base in ("ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(base):
            candidates.append(os.path.join(os.environ[base], "Git", "bin", "bash.exe"))
    for path in candidates:
        if os.path.isfile(path) and "system32" not in path.lower():
            return path
    return None


BASH = _git_bash()


def in_git_bash(cwd, command, env=None):
    """Run one command line in Git Bash, with python3 meaning this interpreter, as the agent's Bash tool would."""
    script = ('python3() { "%s" "$@"; }; cd "%s" && %s'
              % (sys.executable.replace("\\", "/"), str(cwd).replace("\\", "/"), command))
    full = script_env(env_extra=env)  # (NO_PROXY only for a run against the local stand-ins)
    return subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=full, timeout=120)


@pytest.mark.skipif(BASH is None, reason="Git Bash (Git for Windows) is not on this computer")
def test_the_documented_poster_command_in_git_bash(tmp_path):
    project = tmp_path / "proj"
    (project / "public" / "media").mkdir(parents=True)
    (project / "public" / "media" / "acme-logo-16x9.mp4").write_bytes(media.MP4)
    scripts = os.path.join(SKILLS, "3d-logo-animation").replace("\\", "/")
    with open(os.path.join(SKILLS, "3d-logo-animation", "SKILL.md"), encoding="utf-8") as fh:
        line = next(x for x in fh.read().splitlines() if "--poster" in x and x.startswith("python3 "))
    command = line.replace("scripts/", scripts + "/scripts/", 1)
    assert "--poster /media/acme-logo.png" in command
    probe = in_git_bash(project, 'python3 -c "import sys; print(sys.argv[1])" /media/acme-logo.png')
    assert probe.stdout.strip() != "/media/acme-logo.png", "this Git Bash does not rewrite paths: nothing to check"
    for env in (None, {"MSYS_NO_PATHCONV": "1"}):
        r = in_git_bash(project, command, env)
        assert r.returncode == 0, (env, r.stderr)
        assert 'poster=\\"/media/acme-logo.png\\"' in r.stdout and "Program Files" not in r.stdout, (env, r.stdout)
    r = in_git_bash(project, command.replace("/media/acme-logo.png", "/tmp/acme-logo.png"))
    assert r.returncode == 2 and "MSYS_NO_PATHCONV=1" in r.stderr and r.stdout == "", r.stderr


@pytest.mark.skipif(BASH is None, reason="Git Bash (Git for Windows) is not on this computer")
def test_the_documented_src_prefix_in_git_bash(tmp_path):
    project = tmp_path / "proj"
    (project / "public" / "logos").mkdir(parents=True)
    (project / "public" / "logos" / "wide.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 100"/>',
                                                          encoding="utf-8")
    script = os.path.join(SKILLS, SCRIPTS["logo_wall"]).replace("\\", "/")
    command = "python3 %s public/logos/*.svg --height 32 --format html --src-prefix /logos" % script
    for env in (None, {"MSYS_NO_PATHCONV": "1"}):
        r = in_git_bash(project, command, env)
        assert r.returncode == 0 and 'src="/logos/wide.svg"' in r.stdout and "Program Files" not in r.stdout, (env, r.stdout,
                                                                                                               r.stderr)
    r = in_git_bash(project, command.replace("--src-prefix /logos", "--src-prefix=/logos"))
    assert r.returncode == 0 and 'src="/logos/wide.svg"' in r.stdout, r.stdout
    r = in_git_bash(project, command.replace("--src-prefix /logos", "--src-prefix /tmp/logos"))
    assert r.returncode == 2 and "MSYS_NO_PATHCONV=1" in r.stderr, r.stderr
    # Git Bash shows its usr/bin at /bin too: /bin/logos cannot be told from /usr/bin/logos once rewritten
    for prefix in ("/bin/logos", "/usr/bin/logos"):
        r = in_git_bash(project, command.replace("--src-prefix /logos", "--src-prefix " + prefix))
        assert r.returncode == 2 and r.stdout == "" and "MSYS_NO_PATHCONV=1" in r.stderr, (prefix, r.stdout, r.stderr)
        r = in_git_bash(project, command.replace("--src-prefix /logos", "--src-prefix " + prefix), {"MSYS_NO_PATHCONV": "1"})
        assert r.returncode == 0 and 'src="%s/wide.svg"' % prefix in r.stdout, (prefix, r.stdout, r.stderr)
    r = in_git_bash(project, command.replace("--src-prefix /logos", "--src-prefix /usr/share/logos"))
    assert r.returncode == 0 and 'src="/usr/share/logos/wide.svg"' in r.stdout, r.stdout
