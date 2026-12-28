//! Start an independent login session or a nested Wayland desktop.
use std::env;
use std::error::Error;
use std::fs;
use std::io::{self, BufRead, BufReader, Write};
use std::os::unix::fs::DirBuilderExt;
use std::path::PathBuf;
use std::process::{self, Command, Stdio};
use std::thread;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

type Result<T> = std::result::Result<T, Box<dyn Error>>;

fn main() {
    let result = match env::args().nth(1).as_deref() {
        Some("start") => start(true),
        Some("login") => start(false),
        Some("status") => status(),
        _ => Err("Запусти ./atom session из каталога проекта".into()),
    };
    if let Err(e) = result {
        eprintln!("Atom: {e}");
        process::exit(1);
    }
}

struct Runtime(PathBuf);
impl Drop for Runtime {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn start(nested: bool) -> Result<()> {
    if !nested && ["WAYLAND_DISPLAY", "DISPLAY"].iter().any(|key| env::var_os(key).is_some_and(|s| !s.is_empty())) {
        return Err("Для входа в Atom выбери его в меню сеансов.".into());
    }
    if nested && env::var("WAYLAND_DISPLAY").unwrap_or_default().is_empty() {
        return Err("Для вложенного сеанса открой терминал в KDE Wayland.".into());
    }
    if env::var_os("ATOM_RUNTIME").is_some() {
        return Err("Сеанс Atom уже запущен внутри этого окна.".into());
    }
    let root = PathBuf::from(env::var("ATOM_ROOT")?).canonicalize()?;
    let base = PathBuf::from(env::var("XDG_RUNTIME_DIR")?);
    if !base.is_absolute() {
        return Err("Некорректный каталог XDG_RUNTIME_DIR".into());
    }
    let dir = base.join(format!("atom-{}", process::id()));
    fs::DirBuilder::new().mode(0o700).create(&dir)?;
    let rt = Runtime(dir);
    let config = rt.0.join("sway.conf");
    let bin = env::current_exe()?.canonicalize()?;
    let mut paths = vec![
        root.join("desktop"),
        bin.parent().ok_or("Нет каталога bin")?.to_owned(),
    ];
    paths.extend(env::split_paths(&env::var_os("PATH").unwrap_or_default()));
    let path = env::join_paths(paths)?;

    let prepared = Command::new(root.join("desktop/atom-ui"))
        .arg("prepare")
        .env("ATOM_KIND", if nested { "nested" } else { "login" })
        .env("ATOM_RUNTIME", &rt.0)
        .env("QT_QPA_PLATFORM", "offscreen")
        .status()?;
    if !prepared.success() {
        return Err("Не удалось подготовить профиль.".into());
    }
    // The login session inherits the user's existing bus for portals and desktop
    // activation. A nested test desktop gets a separate, short-lived one.
    let mut run = if nested || env::var_os("DBUS_SESSION_BUS_ADDRESS").is_none() {
        let mut bus = Command::new("dbus-run-session");
        bus.args(["--", "sway"]);
        bus
    } else {
        Command::new("sway")
    };
    if nested {
        run.env("WLR_BACKENDS", "wayland").env("WLR_WL_OUTPUTS", "1");
    } else {
        run.env_remove("WAYLAND_DISPLAY")
            .env_remove("WLR_BACKENDS")
            .env_remove("WLR_WL_OUTPUTS");
    }
    let status = run
        .arg("-c")
        .arg(config)
        .env("PATH", path)
        .env("ATOM_RUNTIME", &rt.0)
        .env("ATOM_KIND", if nested { "nested" } else { "login" })
        .env("XDG_SESSION_TYPE", "wayland")
        .env("XDG_CURRENT_DESKTOP", "sway")
        .env("QT_QPA_PLATFORM", "wayland;xcb")
        .env_remove("SWAYSOCK")
        .env_remove("I3SOCK")
        .env_remove("DISPLAY")
        .current_dir(env::var("HOME")?)
        .status()?;
    if !status.success() {
        return Err(format!("Sway завершился со статусом {status}").into());
    }
    Ok(())
}

fn used_mib(info: &str) -> Option<u64> {
    let kb = |field: &str| -> Option<u64> {
        info.lines().find_map(|line| {
            line.strip_prefix(field)?
                .split_whitespace()
                .next()?
                .parse()
                .ok()
        })
    };
    Some(kb("MemTotal:")?.checked_sub(kb("MemAvailable:")?)? / 1024)
}

// Fixed names only. Click events cannot inject a command, argument or filename.
fn click_action(line: &str) -> Option<&'static str> {
    let (_, part) = line.split_once("\"name\"")?;
    let name = part.trim_start().strip_prefix(':')?.trim_start().strip_prefix('"')?.split('"').next()?;
    // A scroll event on the bar must never close or hide a window.
    let (_, button) = line.split_once("\"button\"")?;
    let button = button.trim_start().strip_prefix(':')?.trim_start();
    if button.split([',', '}']).next()?.trim() != "1" {
        return None;
    }
    ["launcher", "settings", "files", "controls", "profiles", "monitor", "cycle", "logout", "windows",
     "minimize", "maximize", "close"]
        .into_iter().find(|action| *action == name)
}

fn listen() {
    for line in io::stdin().lock().lines().map_while(|line| line.ok()) {
        if let Some(action) = click_action(&line) {
            let _ = Command::new("atom-ui")
                .arg(action)
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .spawn()
                .map(|mut child| thread::spawn(move || child.wait()));
        }
    }
}

fn cpu_sample(raw: &str) -> Option<(u64, u64)> {
    let line = raw.lines().next()?.strip_prefix("cpu ")?;
    let fields = line.split_whitespace().take(8)
        .map(str::parse::<u64>).collect::<std::result::Result<Vec<_>, _>>().ok()?;
    Some((fields.iter().sum(), fields.get(3)? + fields.get(4).copied().unwrap_or(0)))
}

fn load(old: (u64, u64), new: (u64, u64)) -> Option<u64> {
    let total = new.0.checked_sub(old.0)?;
    let idle = new.1.checked_sub(old.1)?;
    total.checked_sub(idle)?.checked_mul(100)?.checked_div(total)
}

fn battery() -> Option<(u64, bool)> {
    for entry in fs::read_dir("/sys/class/power_supply").ok()?.flatten() {
        let path = entry.path();
        let read = |file: &str| fs::read_to_string(path.join(file)).unwrap_or_default();
        if read("type").trim() == "Battery" && read("scope").trim() != "Device" {
            if let Ok(charge) = read("capacity").trim().parse::<u64>() {
                return Some((charge.min(100), read("status").trim() == "Discharging"));
            }
        }
    }
    None
}

fn economical(mode: &str, battery: Option<(u64, bool)>) -> bool {
    mode == "2" || (mode == "0" && matches!(battery, Some((_, true))))
}

fn read_cpu() -> Option<(u64, u64)> {
    let mut line = String::new();
    BufReader::with_capacity(256, fs::File::open("/proc/stat").ok()?).read_line(&mut line).ok()?;
    cpu_sample(&line)
}

fn low_memory(info: &str, already_low: bool) -> bool {
    // Use reclaimable memory too. Hysteresis prevents flicker near the threshold.
    let available = info.lines().find_map(|line| {
        line.strip_prefix("MemAvailable:")?.split_whitespace().next()?.parse::<u64>().ok()
    });
    let threshold = if already_low { 768 } else { 384 };
    available.is_some_and(|kb| kb < threshold * 1024)
}

fn block(name: &str, text: &str, color: &str) -> String {
    // All values are fixed labels or formatted numbers. Filter clock output too.
    let safe: String = text.chars().filter(|ch| !ch.is_control() && *ch != '"' && *ch != '\\').collect();
    format!(r##"{{"name":"{name}","full_text":" {safe} ","color":"{color}","separator":false,"separator_block_width":8}}"##)
}

fn status() -> Result<()> {
    let rt = PathBuf::from(env::var("ATOM_RUNTIME")?);
    let mut clock = String::new();
    let mut displayed = None;
    let mut previous = None;
    let mut pressure = false;
    let mut charge = None;
    let mut last_battery = None;
    let mut last_slow = None;
    println!(r#"{{"version":1,"click_events":true}}"#);
    println!("[");
    thread::spawn(listen);
    loop {
        let minute = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs() / 60;
        if displayed != Some(minute) {
            displayed = Some(minute);
            if let Ok(date) = Command::new("date").arg("+%d.%m   %H:%M").output() {
                clock = String::from_utf8_lossy(&date.stdout).trim().to_string();
            }
        }
        let now = std::time::Instant::now();
        if last_battery.map_or(true, |t| now.duration_since(t) >= Duration::from_secs(30)) {
            charge = battery();
            last_battery = Some(now);
        }
        let power = fs::read_to_string(rt.join("power")).unwrap_or_default();
        let slow = economical(power.trim(), charge);
        if last_slow != Some(slow) {
            let _ = fs::write(rt.join("slow"), if slow { "1" } else { "0" });
            last_slow = Some(slow);
        }
        let current = read_cpu();
        let cpu = previous.zip(current).and_then(|(old, new)| load(old, new))
            .map(|n| format!("{n}%")).unwrap_or_else(|| "…".into());
        previous = current;
        let mode = fs::read_to_string(rt.join("mode")).unwrap_or_default();
        let info = fs::read_to_string("/proc/meminfo").unwrap_or_default();
        pressure = low_memory(&info, pressure);
        let mem = used_mib(&info)
            .map(|m| format!("{:.1} GiB", m as f64 / 1024.0)).unwrap_or_default();
        let mint = "#9ad9bc";
        let normal = "#c0d3d4";
        let mut blocks = vec![
            block("launcher", "atom  ▾", mint),
            block("files", "Файлы", normal),
            block("windows", "Окна", normal),
            block("controls", "Центр", mint),
            block("profiles", "Профили", normal),
            block("cycle", mode.trim(), mint),
            block("monitor", &format!("CPU {cpu}   {mem}"), if pressure { "#ff998c" } else { normal }),
        ];
        if let Some((percent, draining)) = charge {
            let low = draining && percent <= 15;
            blocks.push(block("monitor", &format!("BAT {percent}%"), if low { "#ff998c" } else { normal }));
        }
        blocks.push(block("settings", &clock, normal));
        blocks.push(block("logout", "Выход", "#e7be8b"));
        blocks.push(block("minimize", "−", normal));
        blocks.push(block("maximize", "□", normal));
        blocks.push(block("close", "×", "#ffab9d"));
        if writeln!(io::stdout(), "[{}],", blocks.join(",")).is_err() {
            return Ok(());
        }
        thread::sleep(Duration::from_secs(if slow { 8 } else { 2 }));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn subtract_available_not_free() {
        assert_eq!(used_mib("MemFree: 128 kB\nMemTotal: 8192 kB\nMemAvailable: 3072 kB"), Some(5));
    }
    #[test]
    fn incomplete_or_invalid_counters() {
        assert_eq!(used_mib("MemTotal: 1 kB"), None);
        assert_eq!(used_mib("MemTotal: 1 kB\nMemAvailable: 2 kB"), None);
    }
    #[test]
    fn cpu_delta_omits_guest_and_iowait() {
        assert_eq!(cpu_sample("cpu  10 5 5 70 10 0 0 0 99 0"), Some((100, 80)));
        assert_eq!(load((100, 80), (200, 130)), Some(50));
        assert_eq!(load((1, 0), (1, 0)), None);
        assert_eq!(load((10, 4), (2, 1)), None);
    }
    #[test]
    fn restrict_bar_commands() {
        assert_eq!(click_action(r#",{"name": "files","button":1}"#), Some("files"));
        assert_eq!(click_action(r#"{"name":"other"}"#), None);
        assert_eq!(click_action(r#"{"name":"controls","button":1}"#), Some("controls"));
        assert_eq!(click_action(r#"{"name":"profiles","button":1}"#), Some("profiles"));
        assert_eq!(click_action("["), None);
    }
    #[test]
    fn click_controls_need_left_button() {
        assert_eq!(click_action(r#"{"name":"close", "button":1}"#), Some("close"));
        assert_eq!(click_action(r#"{"name":"close","button":4}"#), None);
        assert_eq!(click_action(r#"{"button":10,"name":"maximize"}"#), None);
        assert_eq!(click_action(r#"{"button":1,"name":"anything"}"#), None);
    }
    #[test]
    fn power_policy_and_memory_thresholds() {
        assert!(economical("0", Some((88, true))));
        assert!(!economical("0", Some((88, false))));
        assert!(!economical("0", None));
        assert!(economical("2", None));
        assert!(!economical("1", Some((15, true))));
        assert!(low_memory("MemAvailable: 100000 kB", false));
        assert!(low_memory("MemAvailable: 512000 kB", true));
        assert!(!low_memory("MemAvailable: 512000 kB", false));
        assert!(!low_memory("MemAvailable: 900000 kB", true));
    }
}
