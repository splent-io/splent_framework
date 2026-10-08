"""splent_framework.selenium.common, with selenium and webdriver_manager mocked."""

import importlib
import sys
import types
from unittest.mock import MagicMock

import pytest

MODULE = "splent_framework.selenium.common"


@pytest.fixture
def selenium_stubs(monkeypatch):
    """Stub every selenium / webdriver_manager module the helper imports."""
    webdriver = MagicMock(name="webdriver")
    selenium = types.ModuleType("selenium")
    selenium.webdriver = webdriver

    chrome_service = types.ModuleType("selenium.webdriver.chrome.service")
    chrome_service.Service = MagicMock(name="ChromeService")
    firefox_service = types.ModuleType("selenium.webdriver.firefox.service")
    firefox_service.Service = MagicMock(name="FirefoxService")

    wdm_chrome = types.ModuleType("webdriver_manager.chrome")
    wdm_chrome.ChromeDriverManager = MagicMock(name="ChromeDriverManager")
    wdm_chrome.ChromeDriverManager.return_value.install.return_value = "/bin/cd"
    wdm_firefox = types.ModuleType("webdriver_manager.firefox")
    wdm_firefox.GeckoDriverManager = MagicMock(name="GeckoDriverManager")
    wdm_firefox.GeckoDriverManager.return_value.install.return_value = "/bin/gd"

    modules = {
        "selenium": selenium,
        "selenium.webdriver": webdriver,
        "selenium.webdriver.chrome": types.ModuleType("selenium.webdriver.chrome"),
        "selenium.webdriver.chrome.service": chrome_service,
        "selenium.webdriver.firefox": types.ModuleType("selenium.webdriver.firefox"),
        "selenium.webdriver.firefox.service": firefox_service,
        "webdriver_manager": types.ModuleType("webdriver_manager"),
        "webdriver_manager.chrome": wdm_chrome,
        "webdriver_manager.firefox": wdm_firefox,
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.delitem(sys.modules, MODULE, raising=False)
    for name in ("SELENIUM_GRID_URL", "SELENIUM_BROWSER"):
        monkeypatch.delenv(name, raising=False)

    return types.SimpleNamespace(
        webdriver=webdriver,
        chrome_service=chrome_service.Service,
        firefox_service=firefox_service.Service,
        chrome_manager=wdm_chrome.ChromeDriverManager,
        gecko_manager=wdm_firefox.GeckoDriverManager,
    )


@pytest.fixture
def common(selenium_stubs):
    return importlib.import_module(MODULE)


def test_local_chrome_by_default(common, selenium_stubs):
    wd = selenium_stubs.webdriver
    driver = common.initialize_driver()

    selenium_stubs.chrome_service.assert_called_once_with("/bin/cd")
    wd.Chrome.assert_called_once_with(
        service=selenium_stubs.chrome_service.return_value,
        options=wd.ChromeOptions.return_value,
    )
    wd.Remote.assert_not_called()
    assert driver is wd.Chrome.return_value


def test_local_firefox(common, selenium_stubs):
    wd = selenium_stubs.webdriver
    driver = common.initialize_driver("firefox")

    selenium_stubs.firefox_service.assert_called_once_with("/bin/gd")
    wd.Firefox.assert_called_once_with(
        service=selenium_stubs.firefox_service.return_value,
        options=wd.FirefoxOptions.return_value,
    )
    wd.Chrome.assert_not_called()
    assert driver is wd.Firefox.return_value


def test_browser_from_env_is_case_insensitive(common, selenium_stubs, monkeypatch):
    monkeypatch.setenv("SELENIUM_BROWSER", "FireFox")
    common.initialize_driver()
    selenium_stubs.webdriver.Firefox.assert_called_once()


def test_argument_wins_over_env(common, selenium_stubs, monkeypatch):
    monkeypatch.setenv("SELENIUM_BROWSER", "firefox")
    common.initialize_driver("chrome")
    selenium_stubs.webdriver.Chrome.assert_called_once()
    selenium_stubs.webdriver.Firefox.assert_not_called()


def test_grid_uses_remote_driver(common, selenium_stubs, monkeypatch):
    monkeypatch.setenv("SELENIUM_GRID_URL", "http://selenium-hub:4444/wd/hub")
    wd = selenium_stubs.webdriver
    driver = common.initialize_driver("firefox")

    wd.Remote.assert_called_once_with(
        command_executor="http://selenium-hub:4444/wd/hub",
        options=wd.FirefoxOptions.return_value,
    )
    wd.Firefox.assert_not_called()
    selenium_stubs.gecko_manager.assert_not_called()
    assert driver is wd.Remote.return_value


@pytest.mark.parametrize("grid", [None, "http://hub:4444"])
def test_timeouts_are_set(common, selenium_stubs, monkeypatch, grid):
    if grid:
        monkeypatch.setenv("SELENIUM_GRID_URL", grid)
    driver = common.initialize_driver()
    driver.set_page_load_timeout.assert_called_once_with(30)
    driver.implicitly_wait.assert_called_once_with(10)


def test_unsupported_browser_raises(common, selenium_stubs):
    with pytest.raises(ValueError, match="Unsupported browser 'safari'"):
        common.initialize_driver("safari")
    selenium_stubs.webdriver.Chrome.assert_not_called()


def test_close_driver_quits(common):
    driver = MagicMock()
    common.close_driver(driver)
    driver.quit.assert_called_once_with()


def test_close_driver_accepts_none(common):
    common.close_driver(None)
