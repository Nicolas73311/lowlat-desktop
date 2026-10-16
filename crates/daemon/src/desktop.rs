//! Desktop discovery for a system service and its unprivileged indicator.

use std::os::unix::fs::FileTypeExt;

pub(crate) fn audio_server(
    explicit: Option<String>,
    environment: Option<String>,
    uid: Option<u32>,
) -> Option<String> {
    select_audio_server(explicit, environment, uid, |path| {
        std::fs::metadata(path).is_ok_and(|metadata| metadata.file_type().is_socket())
    })
}

fn select_audio_server(
    explicit: Option<String>,
    environment: Option<String>,
    uid: Option<u32>,
    socket_exists: impl FnOnce(&str) -> bool,
) -> Option<String> {
    explicit.or(environment).or_else(|| {
        let path = format!("/run/user/{}/pulse/native", uid?);
        socket_exists(&path).then(|| format!("unix:{path}"))
    })
}

/// Both Waybar and AppIndicator desktops expose this property. A watcher
/// without a registered host cannot provide visible controls. Bound the call
/// so an unresponsive panel cannot hold the visibility monitor indefinitely.
pub(crate) fn tray_host_available() -> bool {
    std::process::Command::new("/usr/bin/busctl")
        .args([
            "--user",
            "--timeout=1s",
            "get-property",
            "org.kde.StatusNotifierWatcher",
            "/StatusNotifierWatcher",
            "org.kde.StatusNotifierWatcher",
            "IsStatusNotifierHostRegistered",
        ])
        .output()
        .is_ok_and(|output| output.status.success() && output.stdout == b"b true\n")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn audio_follows_active_uid_and_requires_a_socket() {
        assert_eq!(
            select_audio_server(None, None, Some(2017), |path| path
                == "/run/user/2017/pulse/native"),
            Some("unix:/run/user/2017/pulse/native".into())
        );
        assert_eq!(select_audio_server(None, None, Some(2017), |_| false), None);
        assert_eq!(select_audio_server(None, None, None, |_| true), None);
    }

    #[test]
    fn explicit_audio_settings_take_precedence() {
        assert_eq!(
            select_audio_server(Some("custom".into()), Some("env".into()), Some(42), |_| {
                panic!("explicit server must bypass discovery")
            }),
            Some("custom".into())
        );
        assert_eq!(
            select_audio_server(None, Some("env".into()), None, |_| false),
            Some("env".into())
        );
    }
}
