//! Launch only a nested Sway. Never install a session or change the host's config.
use std::env;
use std::error::Error;
use std::fs;
use std::io::{self, Write};
use std::os::unix::fs::DirBuilderExt;
use std::path::PathBuf;
use std::process::{self, Command};
use std::thread;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

type Result<T> = std::result::Result<T, Box<dyn Error>>;

fn main() {
    let result = match env::args().nth(1).as_deref() {
        Some("start") => start(),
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

fn start() -> Result<()> {
    if env::var("WAYLAND_DISPLAY").unwrap_or_default().is_empty() {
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
        .env("ATOM_RUNTIME", &rt.0)
        .env("QT_QPA_PLATFORM", "offscreen")
        .status()?;
    if !prepared.success() {
        return Err("Не удалось подготовить профиль.".into());
    }
    let run = Command::new("dbus-run-session")
        .args(["--", "sway", "-c"])
        .arg(config)
        .env("PATH", path)
        .env("ATOM_RUNTIME", &rt.0)
        .env("WLR_BACKENDS", "wayland")
        .env("WLR_WL_OUTPUTS", "1")
        .env("QT_QPA_PLATFORM", "wayland")
        .env_remove("SWAYSOCK")
        .env_remove("I3SOCK")
        .env_remove("DISPLAY")
        .status()?;
    if !run.success() {
        return Err(format!("Sway завершился со статусом {run}").into());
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

// Swaybar accepts a plain line for each update. No constant redraw or shell loop.
fn status() -> Result<()> {
    let rt = PathBuf::from(env::var("ATOM_RUNTIME")?);
    let mut clock = String::new();
    let mut displayed = None;
    loop {
        // Keep local timezone handling in date, but spawn it only on minute changes.
        let minute = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs() / 60;
        if displayed != Some(minute) {
            displayed = Some(minute);
            if let Ok(date) = Command::new("date").arg("+%d.%m   %H:%M").output() {
                clock = String::from_utf8_lossy(&date.stdout).trim().to_string();
            }
        }
        let mode = fs::read_to_string(rt.join("mode")).unwrap_or_default();
        let mem = fs::read_to_string("/proc/meminfo")
            .ok()
            .and_then(|s| used_mib(&s))
            .map(|m| format!("RAM  {m} MiB"))
            .unwrap_or_default();
        if writeln!(
            io::stdout(),
            "atom    /    {}      ·      {mem}      ·      {clock}   ",
            mode.trim()
        )
        .is_err()
        {
            return Ok(());
        }
        thread::sleep(Duration::from_secs(2));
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
}
