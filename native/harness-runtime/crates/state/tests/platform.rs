//! What the store asks of the operating system on every platform it serves: a flush of a file it
//! just wrote, the removal of a read-only file, the `owner.json` lock and the epoch of a store that
//! another connection holds for a moment. The Windows CI job runs this target.

mod common;

use std::fs;
use std::path::PathBuf;
use std::time::Duration;

use rusqlite::Connection;
use state::authority::{Epoch, epoch};
use state::lock::{LOCK_DIRECTORY, LOCK_OWNER, OPERATION, acquire};
use state::platform::{remove_file_writable, sync_file, write_durable};

use common::Repo;

fn tempdir(name: &str) -> PathBuf {
    use std::sync::atomic::{AtomicUsize, Ordering};
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let n = NEXT.fetch_add(1, Ordering::Relaxed);
    let path = std::env::temp_dir().join(format!("hr-platform-{name}-{}-{n}", std::process::id()));
    let _ = fs::remove_dir_all(&path);
    fs::create_dir_all(&path).unwrap();
    path
}

#[test]
fn a_file_just_written_is_flushed_by_its_path() {
    let path = tempdir("sync").join("written.json");
    write_durable(&path, b"{}").unwrap();

    sync_file(&path).unwrap();

    assert_eq!(fs::read(&path).unwrap(), b"{}");
}

#[test]
fn a_read_only_file_is_removed() {
    let path = tempdir("readonly").join("archive.tar");
    fs::write(&path, b"bytes").unwrap();
    let mut permissions = fs::metadata(&path).unwrap().permissions();
    permissions.set_readonly(true);
    fs::set_permissions(&path, permissions).unwrap();

    remove_file_writable(&path).unwrap();

    assert!(!fs::exists(&path).unwrap());
}

#[test]
fn the_owner_record_is_locked_while_the_lock_is_held_and_released_cleanly() {
    let state = tempdir("lock");
    let lock = acquire(&state, OPERATION).unwrap();
    let owner = state.join(LOCK_DIRECTORY).join(LOCK_OWNER);

    let second = fs::File::open(&owner).unwrap().try_lock();

    assert!(
        matches!(second, Err(fs::TryLockError::WouldBlock)),
        "{second:?}"
    );
    lock.release().unwrap();
    assert!(!fs::exists(state.join(LOCK_DIRECTORY)).unwrap());
}

#[test]
fn another_reader_reads_the_owner_record_while_the_lock_is_held() {
    let state = tempdir("lock-read");
    let lock = acquire(&state, OPERATION).unwrap();
    let owner = state.join(LOCK_DIRECTORY).join(LOCK_OWNER);

    let record: serde_json::Value = serde_json::from_slice(&fs::read(&owner).unwrap()).unwrap();

    assert_eq!(record["pid"], std::process::id());
    assert_eq!(record["operation"], OPERATION);
    lock.release().unwrap();
}

#[test]
fn another_reader_shares_the_owner_record_lock_while_the_lock_is_held() {
    // Unlike a plain read, a shared lock conflicts with an exclusive one on every platform, so
    // this test catches an exclusive owner lock on Linux too, not only under Windows CI.
    let state = tempdir("lock-shared");
    let lock = acquire(&state, OPERATION).unwrap();
    let owner = state.join(LOCK_DIRECTORY).join(LOCK_OWNER);

    let reader = fs::File::open(&owner).unwrap();
    let shared = reader.try_lock_shared();

    assert!(shared.is_ok(), "{shared:?}");
    drop(reader);
    lock.release().unwrap();
}

#[test]
fn the_epoch_waits_for_a_store_that_another_connection_holds_for_a_moment() {
    let repo = Repo::new("platform-epoch");
    state::migrate::run(&repo.root, &common::approval()).unwrap();
    let state = repo.state();
    let holder = Connection::open(state.join("runtime.db")).unwrap();
    holder
        .execute_batch(
            "PRAGMA locking_mode = EXCLUSIVE;
             BEGIN EXCLUSIVE;
             UPDATE store_meta SET value = value WHERE key = 'store_id';
             COMMIT;",
        )
        .unwrap();

    let epoch = std::thread::scope(|scope| {
        scope.spawn(move || {
            std::thread::sleep(Duration::from_millis(200));
            drop(holder);
        });
        epoch(&state)
    });

    assert!(matches!(epoch, Epoch::Store(_)), "{epoch:?}");
}

#[test]
fn an_unreadable_pointer_is_an_inconsistent_epoch_not_the_file_ledger() {
    let state = tempdir("pointer");
    fs::create_dir_all(state.join("ledger.json")).unwrap();

    assert!(matches!(epoch(&state), Epoch::Inconsistent(_)));
}

#[test]
fn a_store_locked_past_the_timeout_is_unreadable_not_a_different_store() {
    let repo = Repo::new("platform-epoch-locked");
    state::migrate::run(&repo.root, &common::approval()).unwrap();
    let holder = Connection::open(repo.state().join("runtime.db")).unwrap();
    holder
        .execute_batch(
            "PRAGMA locking_mode = EXCLUSIVE;
             BEGIN EXCLUSIVE;
             UPDATE store_meta SET value = value WHERE key = 'store_id';
             COMMIT;",
        )
        .unwrap();

    let epoch = epoch(&repo.state());

    drop(holder);
    let Epoch::Inconsistent(reason) = epoch else {
        panic!("{epoch:?}");
    };
    assert!(reason.contains("cannot be read"), "{reason}");
}
