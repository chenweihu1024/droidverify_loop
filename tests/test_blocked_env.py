from dvl.tools.gradle_tool import check_env_fault


def test_daemon_disappeared_is_blocked_env():
    fault = check_env_fault("Gradle build daemon disappeared unexpectedly")
    assert fault is not None
    assert fault["blocked"] is True
    assert fault["blocker_type"] == "ENV_GRADLE"


def test_oom_is_blocked_env():
    fault = check_env_fault("java.lang.OutOfMemoryError: Java heap space")
    assert fault is not None


def test_could_not_resolve_is_blocked_env():
    fault = check_env_fault("Could not resolve com.android.tools.build:gradle:8.0.0")
    assert fault is not None


def test_compile_error_is_not_env_fault():
    fault = check_env_fault("e: MainActivity.kt:12:5 Unresolved reference: UserRepo")
    assert fault is None
