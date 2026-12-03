//! Stock adapter files shipped inside the binary.
//!
//! The default `/traex` route needs its Python adapter before the first
//! message arrives. Writing it here keeps the CLI and menu-bar installs
//! self-contained: no release asset or repository checkout is required.

use std::io;
use std::path::Path;

const TRAEX_ADAPTER: &str = include_str!("../scripts/traex_session.py");
const TRAEX_ADAPTER_NAME: &str = "traex_session.py";

/// Materialize the stock adapter under `<home>/scripts`.
///
/// The runtime home is created before this is called. The write is atomic
/// and private so an interrupted startup cannot leave a partial script.
pub fn ensure_stock_adapters(home: &Path) -> io::Result<()> {
    let scripts = home.join("scripts");
    std::fs::create_dir_all(&scripts)?;
    let target = scripts.join(TRAEX_ADAPTER_NAME);
    let current = std::fs::read(&target).ok();
    if current.as_deref() == Some(TRAEX_ADAPTER.as_bytes()) {
        return Ok(());
    }

    let staged = scripts.join(".traex_session.py.tmp");
    std::fs::write(&staged, TRAEX_ADAPTER)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&staged, std::fs::Permissions::from_mode(0o600))?;
    }
    std::fs::rename(&staged, &target)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn writes_the_private_adapter_and_refreshes_drift() {
        let home = std::env::temp_dir().join(format!(
            "slashie-stock-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&home).unwrap();
        ensure_stock_adapters(&home).unwrap();

        let adapter = home.join("scripts").join(TRAEX_ADAPTER_NAME);
        assert_eq!(std::fs::read_to_string(&adapter).unwrap(), TRAEX_ADAPTER);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(
                adapter.metadata().unwrap().permissions().mode() & 0o777,
                0o600
            );
        }

        std::fs::write(&adapter, "stale").unwrap();
        ensure_stock_adapters(&home).unwrap();
        assert_eq!(std::fs::read_to_string(&adapter).unwrap(), TRAEX_ADAPTER);
        assert!(!home.join("scripts").join(".traex_session.py.tmp").exists());
        std::fs::remove_dir_all(&home).unwrap();
    }
}
