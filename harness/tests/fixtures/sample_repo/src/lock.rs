use std::fs::File;

/// Held while one process indexes a project, so a second process waits
/// instead of redoing the same files.
pub struct IndexLock {
    file: File,
}

impl IndexLock {
    pub fn acquire(path: &std::path::Path) -> std::io::Result<IndexLock> {
        let file = File::create(path)?;
        file.lock()?;
        Ok(IndexLock { file })
    }
}
