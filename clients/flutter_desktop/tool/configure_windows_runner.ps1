param(
  [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = "Stop"

$runnerDir = Join-Path $ProjectRoot "windows/runner"
if (-not (Test-Path -LiteralPath $runnerDir)) {
  throw "Windows runner directory not found: $runnerDir. Run 'flutter create --platforms=windows .' first."
}

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Read-Utf8([string]$Path) {
  return [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
}

function Write-Utf8([string]$Path, [string]$Content) {
  [System.IO.File]::WriteAllText($Path, $Content, $utf8NoBom)
}

# 1. Copy ScribeForge brand icon into the Windows runner resources.
$sourceIcon = Join-Path $ProjectRoot "assets/branding/app_icon.ico"
$targetIcon = Join-Path $runnerDir "resources/app_icon.ico"
if (-not (Test-Path -LiteralPath $sourceIcon)) {
  throw "Brand icon not found: $sourceIcon"
}
$targetIconDir = Split-Path -Parent $targetIcon
if (-not (Test-Path -LiteralPath $targetIconDir)) {
  New-Item -ItemType Directory -Force -Path $targetIconDir | Out-Null
}
Copy-Item -Force -LiteralPath $sourceIcon -Destination $targetIcon

# 2. Patch main.cpp: branded window title and spacious initial logical size.
$mainCppPath = Join-Path $runnerDir "main.cpp"
if (Test-Path -LiteralPath $mainCppPath) {
  $mainCpp = Read-Utf8 $mainCppPath
  $mainCpp = $mainCpp -replace 'L"scribeforge_desktop"', 'L"ScribeForge"'
  $mainCpp = [regex]::Replace(
    $mainCpp,
    'Win32Window::Size\s+size\(\s*\d+\s*,\s*\d+\s*\);',
    'Win32Window::Size size(1480, 920);'
  )
  Write-Utf8 $mainCppPath $mainCpp
}

# 3. Patch Runner.rc: branded product metadata (preserve OriginalFilename .exe).
$runnerRcPath = Join-Path $runnerDir "Runner.rc"
if (Test-Path -LiteralPath $runnerRcPath) {
  $runnerRc = Read-Utf8 $runnerRcPath
  $runnerRc = $runnerRc.Replace('"com.example"', '"ScribeForge"')
  $runnerRc = $runnerRc.Replace('Copyright (C) 2026 com.example.', 'Copyright (C) 2026 ScribeForge.')
  $runnerRc = $runnerRc.Replace('"scribeforge_desktop"', '"ScribeForge"')
  Write-Utf8 $runnerRcPath $runnerRc
}

# 4. Patch win32_window.cpp: WNDCLASSEX with hIcon/hIconSm, WM_SETICON,
#    work-area-aware centered startup size, and WM_GETMINMAXINFO min size.
$win32Path = Join-Path $runnerDir "win32_window.cpp"
if (Test-Path -LiteralPath $win32Path) {
  $win32 = Read-Utf8 $win32Path
  $modified = $false

  if ($win32 -notmatch '#include\s+<algorithm>') {
    $win32 = $win32.Replace(
      '#include <flutter_windows.h>',
      "#include <algorithm>`r`n#include <flutter_windows.h>"
    )
    $modified = $true
  }

  if ($win32 -notmatch 'WNDCLASSEX') {
    $oldRegistrar = @'
    WNDCLASS window_class{};
    window_class.hCursor = LoadCursor(nullptr, IDC_ARROW);
    window_class.lpszClassName = kWindowClassName;
    window_class.style = CS_HREDRAW | CS_VREDRAW;
    window_class.cbClsExtra = 0;
    window_class.cbWndExtra = 0;
    window_class.hInstance = GetModuleHandle(nullptr);
    window_class.hIcon =
        LoadIcon(window_class.hInstance, MAKEINTRESOURCE(IDI_APP_ICON));
    window_class.hbrBackground = 0;
    window_class.lpszMenuName = nullptr;
    window_class.lpfnWndProc = Win32Window::WndProc;
    RegisterClass(&window_class);
'@
    $newRegistrar = @'
    WNDCLASSEX window_class{};
    window_class.cbSize = sizeof(WNDCLASSEX);
    window_class.hCursor = LoadCursor(nullptr, IDC_ARROW);
    window_class.lpszClassName = kWindowClassName;
    window_class.style = CS_HREDRAW | CS_VREDRAW;
    window_class.cbClsExtra = 0;
    window_class.cbWndExtra = 0;
    window_class.hInstance = GetModuleHandle(nullptr);
    window_class.hIcon = static_cast<HICON>(LoadImage(
        window_class.hInstance, MAKEINTRESOURCE(IDI_APP_ICON), IMAGE_ICON,
        GetSystemMetrics(SM_CXICON), GetSystemMetrics(SM_CYICON),
        LR_DEFAULTCOLOR));
    window_class.hIconSm = static_cast<HICON>(LoadImage(
        window_class.hInstance, MAKEINTRESOURCE(IDI_APP_ICON), IMAGE_ICON,
        GetSystemMetrics(SM_CXSMICON), GetSystemMetrics(SM_CYSMICON),
        LR_DEFAULTCOLOR));
    window_class.hbrBackground = 0;
    window_class.lpszMenuName = nullptr;
    window_class.lpfnWndProc = Win32Window::WndProc;
    RegisterClassEx(&window_class);
'@
    $normalizedOld = ($oldRegistrar -replace "`r?`n", "`r`n").TrimEnd()
    $normalizedNew = ($newRegistrar -replace "`r?`n", "`r`n").TrimEnd()
    $win32Normalized = $win32 -replace "`r?`n", "`r`n"
    if ($win32Normalized.Contains($normalizedOld)) {
      $win32 = $win32Normalized.Replace($normalizedOld, $normalizedNew)
      $modified = $true
    } else {
      throw "Could not locate WNDCLASS registration block in $win32Path"
    }
  }

  if ($win32 -notmatch 'rcWork') {
    $oldCreate = @'
  HWND window = CreateWindow(
      window_class, title.c_str(), WS_OVERLAPPEDWINDOW,
      Scale(origin.x, scale_factor), Scale(origin.y, scale_factor),
      Scale(size.width, scale_factor), Scale(size.height, scale_factor),
      nullptr, nullptr, GetModuleHandle(nullptr), this);

  if (!window) {
    return false;
  }

  UpdateTheme(window);
'@
    $newCreate = @'
  MONITORINFO monitor_info{};
  monitor_info.cbSize = sizeof(MONITORINFO);
  RECT work_area{};
  if (GetMonitorInfo(monitor, &monitor_info)) {
    work_area = monitor_info.rcWork;
  } else {
    SystemParametersInfo(SPI_GETWORKAREA, 0, &work_area, 0);
  }
  const int work_width = work_area.right - work_area.left;
  const int work_height = work_area.bottom - work_area.top;
  const int desired_width = Scale(size.width, scale_factor);
  const int desired_height = Scale(size.height, scale_factor);
  const int max_width = static_cast<int>(work_width * 0.92);
  const int max_height = static_cast<int>(work_height * 0.92);
  const int final_width = (desired_width < max_width) ? desired_width : max_width;
  const int final_height = (desired_height < max_height) ? desired_height : max_height;
  const int pos_x = work_area.left + (work_width - final_width) / 2;
  const int pos_y = work_area.top + (work_height - final_height) / 2;

  HWND window = CreateWindow(
      window_class, title.c_str(), WS_OVERLAPPEDWINDOW,
      pos_x, pos_y, final_width, final_height,
      nullptr, nullptr, GetModuleHandle(nullptr), this);

  if (!window) {
    return false;
  }

  HINSTANCE instance = GetModuleHandle(nullptr);
  HICON big_icon = static_cast<HICON>(LoadImage(
      instance, MAKEINTRESOURCE(IDI_APP_ICON), IMAGE_ICON,
      GetSystemMetrics(SM_CXICON), GetSystemMetrics(SM_CYICON),
      LR_DEFAULTCOLOR));
  HICON small_icon = static_cast<HICON>(LoadImage(
      instance, MAKEINTRESOURCE(IDI_APP_ICON), IMAGE_ICON,
      GetSystemMetrics(SM_CXSMICON), GetSystemMetrics(SM_CYSMICON),
      LR_DEFAULTCOLOR));
  if (big_icon != nullptr) {
    SendMessage(window, WM_SETICON, ICON_BIG,
                reinterpret_cast<LPARAM>(big_icon));
  }
  if (small_icon != nullptr) {
    SendMessage(window, WM_SETICON, ICON_SMALL,
                reinterpret_cast<LPARAM>(small_icon));
  }

  UpdateTheme(window);
'@
    $normalizedOld = ($oldCreate -replace "`r?`n", "`r`n").TrimEnd()
    $normalizedNew = ($newCreate -replace "`r?`n", "`r`n").TrimEnd()
    $win32Normalized = $win32 -replace "`r?`n", "`r`n"
    if ($win32Normalized.Contains($normalizedOld)) {
      $win32 = $win32Normalized.Replace($normalizedOld, $normalizedNew)
      $modified = $true
    } else {
      throw "Could not locate CreateWindow block in $win32Path"
    }
  }

  if ($win32 -notmatch 'WM_GETMINMAXINFO') {
    $oldHandler = @'
    case WM_DESTROY:
'@
    $newHandler = @'
    case WM_GETMINMAXINFO: {
      auto* min_max = reinterpret_cast<MINMAXINFO*>(lparam);
      HMONITOR monitor =
          MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
      UINT dpi = FlutterDesktopGetDpiForMonitor(monitor);
      double scale_factor = dpi / 96.0;
      MONITORINFO monitor_info{};
      monitor_info.cbSize = sizeof(MONITORINFO);
      RECT work_area{};
      int min_width = Scale(800, scale_factor);
      int min_height = Scale(600, scale_factor);
      if (GetMonitorInfo(monitor, &monitor_info)) {
        work_area = monitor_info.rcWork;
        int work_width = work_area.right - work_area.left;
        int work_height = work_area.bottom - work_area.top;
        min_width = std::min(min_width, work_width);
        min_height = std::min(min_height, work_height);
      }
      min_max->ptMinTrackSize.x = min_width;
      min_max->ptMinTrackSize.y = min_height;
      return 0;
    }

    case WM_DESTROY:
'@
    $normalizedOld = ($oldHandler -replace "`r?`n", "`r`n").TrimEnd()
    $normalizedNew = ($newHandler -replace "`r?`n", "`r`n").TrimEnd()
    $win32Normalized = $win32 -replace "`r?`n", "`r`n"
    if ($win32Normalized.Contains($normalizedOld)) {
      $win32 = $win32Normalized.Replace($normalizedOld, $normalizedNew)
      $modified = $true
    } else {
      throw "Could not locate WM_DESTROY case in $win32Path"
    }
  }

  if ($modified) {
    Write-Utf8 $win32Path $win32
  }
}

Write-Host "Configured Windows runner (icon, title, centered 1480x920 startup, min 800x600)."
