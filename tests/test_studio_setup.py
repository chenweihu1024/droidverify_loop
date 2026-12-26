from pathlib import Path

from dvl.init_cmd import init_project
from dvl.studio import studio_setup


def test_init_generates_studio_files_with_project_root_workdir(tmp_path: Path):
    init_project(tmp_path)
    wrapper = tmp_path / ".dvl/studio/dvl-verify.sh"
    tools = tmp_path / ".dvl/studio/external-tools.xml"
    run_cfg = tmp_path / ".dvl/studio/DVL_Verify.run.xml"
    shared = tmp_path / ".run/DVL_Verify.run.xml"
    idea = tmp_path / ".idea/runConfigurations/DVL_Verify.xml"
    assert wrapper.exists()
    text = wrapper.read_text(encoding="utf-8")
    assert "dvl verify --project" in text
    assert "--mode offline" in text
    assert "--fresh" in text
    xml = tools.read_text(encoding="utf-8")
    assert "$ProjectFileDir$" in xml
    assert str(wrapper.resolve()) in xml
    run_xml = run_cfg.read_text(encoding="utf-8")
    assert "$PROJECT_DIR$" in run_xml
    assert "DVL Verify" in run_xml
    assert shared.exists()
    assert idea.exists()
    assert "DVL Verify" in idea.read_text(encoding="utf-8")
    assert str(wrapper.resolve()) in idea.read_text(encoding="utf-8")


def test_init_writes_run_config_even_when_idea_missing(tmp_path: Path):
    assert not (tmp_path / ".idea").exists()
    result = init_project(tmp_path)
    assert (tmp_path / ".dvl/studio/dvl-verify.sh").exists()
    assert (tmp_path / ".run/DVL_Verify.run.xml").exists()
    assert (tmp_path / ".idea/runConfigurations/DVL_Verify.xml").exists()
    assert result["studio"]["idea_run_configuration"]
    assert result["studio"]["shared_run_configuration"]


def test_studio_setup_refreshes_run_configuration(tmp_path: Path):
    init_project(tmp_path)
    copied = tmp_path / ".idea/runConfigurations/DVL_Verify.xml"
    copied.write_text("stale\n", encoding="utf-8")
    result = studio_setup(tmp_path, write_idea=True)
    assert copied.exists()
    assert "DVL Verify" in copied.read_text(encoding="utf-8")
    assert result["working_directory"] == str(tmp_path.resolve())
