use std::{fs::File, io::{Read, Write}, path::{Path, PathBuf}, time::{Duration, Instant}};

use argon2::{password_hash::PasswordHash, Argon2, PasswordVerifier};
use sha2::{Digest, Sha256};
use zeroize::Zeroizing;

use crate::{tunnel_daemon::random_token, AppError, AppResult};

const SETTINGS_TTL: Duration = Duration::from_secs(300);

pub struct AdminLock {
    hash_file: PathBuf,
    grant: Option<(Zeroizing<String>, Instant)>,
    retry_after: Instant,
}

impl AdminLock {
    pub fn new(hash_file: PathBuf) -> Self {
        Self {
            hash_file,
            grant: None,
            retry_after: Instant::now(),
        }
    }

    pub async fn unlock(&mut self, password: Zeroizing<String>) -> AppResult<String> {
        self.grant = None;
        if Instant::now() < self.retry_after {
            return Err(AppError::new("请稍后再试管理员密码。"));
        }
        if password.is_empty() || password.len() > 512 {
            return Err(AppError::new("管理员密码无效。"));
        }

        let path = self.hash_file.clone();
        let verified = tokio::task::spawn_blocking(move || check_password(&path, &password))
            .await.map_err(|_| AppError::new("无法验证管理员密码。"))??;
        if !verified {
            self.retry_after = Instant::now() + Duration::from_secs(2);
            return Err(AppError::new("管理员密码错误。"));
        }
        let secret = random_token()?;
        let grant = secret.to_string();
        self.grant = Some((secret, Instant::now() + SETTINGS_TTL));
        Ok(grant)
    }

    pub fn require(&self, grant: &str) -> AppResult<()> {
        if self.grant.as_ref().is_some_and(|(secret, deadline)| {
            Instant::now() < *deadline && secret.as_str() == grant
        }) {
            return Ok(());
        }
        Err(AppError::with_code(403, "设置已锁定，请重新输入管理员密码。"))
    }

    pub fn revoke(&mut self, grant: &str) {
        if self.grant.as_ref().is_some_and(|(secret, _)| secret.as_str() == grant) {
            self.grant = None;
        }
    }
}

fn check_password(path: &Path, password: &str) -> AppResult<bool> {
    const INVALID_HASH: &str = "本地管理员 Argon2id 哈希配置无效。";
    let mut hash = String::new();
    File::open(path).and_then(|file| file.take(513).read_to_string(&mut hash))
        .map_err(|_| AppError::new("管理员尚未在本机配置 Argon2id 哈希。"))?;
    if hash.len() > 512 {
        return Err(AppError::new(INVALID_HASH));
    }
    let parsed = PasswordHash::new(hash.trim()).map_err(|_| AppError::new(INVALID_HASH))?;
    if parsed.algorithm.as_str() != "argon2id" {
        return Err(AppError::new(INVALID_HASH));
    }
    Ok(Argon2::default().verify_password(password.as_bytes(), &parsed).is_ok())
}

pub fn save_staff_hash(data: &Path, token: &str) -> AppResult<()> {
    const FAILURE: &str = "无法保存店员口令哈希。";
    std::fs::create_dir_all(data).map_err(|_| AppError::new(FAILURE))?;
    let mut file = tempfile::NamedTempFile::new_in(data).map_err(|_| AppError::new(FAILURE))?;
    writeln!(file, "{:x}", Sha256::digest(token.as_bytes())).map_err(|_| AppError::new(FAILURE))?;
    file.as_file().sync_all().map_err(|_| AppError::new(FAILURE))?;
    file.persist(data.join("staff.sha256")).map_err(|_| AppError::new(FAILURE))?;
    Ok(())
}
