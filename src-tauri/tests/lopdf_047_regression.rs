//! Regression coverage for the lopdf 0.44 -> 0.47 update.
//! Synthetic fixtures are generated in-process, so no corpus or fonts are required.
use localpdf_lib::{crypt, pages};
use lopdf::{dictionary, DecompressError, Dictionary, Document, EncryptionState, EncryptionVersion,
    Error, LoadOptions, Object, Permissions, Stream, DEFAULT_MAX_DECOMPRESSED_SIZE};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

static NEXT: AtomicU64 = AtomicU64::new(0);
struct Scratch(PathBuf);
impl Scratch {
    fn new() -> Self {
        let p = std::env::temp_dir().join(format!("localpdf-lopdf047-{}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos(),
            NEXT.fetch_add(1, Ordering::Relaxed)));
        std::fs::create_dir(&p).unwrap();
        Self(p)
    }
    fn path(&self, name: &str) -> PathBuf { self.0.join(name) }
}
impl Drop for Scratch {
    fn drop(&mut self) { let _ = std::fs::remove_dir_all(&self.0); }
}

fn fixture() -> Document {
    let mut doc = Document::with_version("1.7");
    let root = doc.new_object_id();
    let mut kids = Vec::new();
    for n in 1..=2 {
        let stream = doc.add_object(Stream::new(Dictionary::new(),
            format!("% PAGE_{n}\nq\n10 10 20 20 re f\nQ\n").into_bytes()));
        let page = doc.add_object(dictionary! {
            "Type" => "Page", "Parent" => root, "Contents" => stream,
            "MediaBox" => vec![0.into(), 0.into(), 200.into(), 300.into()],
            "Resources" => Dictionary::new(),
        });
        kids.push(Object::Reference(page));
    }
    doc.objects.insert(root, Object::Dictionary(dictionary! {
        "Type" => "Pages", "Kids" => kids, "Count" => 2,
    }));
    let catalog = doc.add_object(dictionary! { "Type" => "Catalog", "Pages" => root });
    doc.trailer.set("Root", catalog);
    doc.trailer.set("ID", Object::Array(vec![
        Object::string_literal("0123456789abcdef"),
        Object::string_literal("fedcba9876543210"),
    ]));
    doc
}
fn save_fixture(path: &Path) {
    fixture().save(path).unwrap();
}
fn markers(path: &Path, expected: &[u32]) {
    let d = Document::load(path).unwrap();
    assert_eq!(d.get_pages().len(), expected.len());
    for (index, n) in expected.iter().enumerate() {
        let id = d.get_pages()[&((index + 1) as u32)];
        let bytes = d.get_page_content_with_limit(id, 4096).unwrap();
        let text = String::from_utf8(bytes).unwrap();
        assert!(text.contains(&format!("PAGE_{n}")), "page {index}: {text}");
        assert_eq!(pages::inherited_rect(&d, id, b"MediaBox"), Some([0., 0., 200., 300.]));
    }
}

#[test]
fn page_operations_preserve_order_and_content() {
    let dir = Scratch::new();
    let source = dir.path("source.pdf");
    save_fixture(&source);
    assert_eq!(pages::count(&source).unwrap(), 2);
    let selected = dir.path("selected.pdf");
    pages::select(&source, &[2, 1], &selected).unwrap();
    markers(&selected, &[2, 1]);
    let rotated = dir.path("rotated.pdf");
    pages::rotate(&selected, &[1], 90, &rotated).unwrap();
    markers(&rotated, &[2, 1]);
    let d = Document::load(&rotated).unwrap();
    assert_eq!(pages::inherited_rotation(&d, d.get_pages()[&1]), 90);
    let cropped = dir.path("cropped.pdf");
    pages::crop(&rotated, pages::Margins { left: 5., bottom: 10., right: 15., top: 20. },
        &[1], &cropped).unwrap();
    markers(&cropped, &[2, 1]);
    let d = Document::load(&cropped).unwrap();
    assert_eq!(pages::inherited_rect(&d, d.get_pages()[&1], b"CropBox"),
        Some([5., 10., 185., 280.]));
    let a = dir.path("a.pdf");
    let b = dir.path("b.pdf");
    pages::split(&source, &[vec![1], vec![2]], &[a.as_path(), b.as_path()]).unwrap();
    markers(&a, &[1]);
    markers(&b, &[2]);
    let merged = dir.path("merged.pdf");
    pages::merge(&[b.as_path(), a.as_path()], &merged).unwrap();
    markers(&merged, &[2, 1]);
}

#[test]
fn truncated_xref_is_recovered_only_in_lenient_mode() {
    let dir = Scratch::new();
    let input = dir.path("no-xref.pdf");
    // Deliberately omit the xref, trailer, startxref and EOF; retain every page object.
    let bytes = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n\
2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 /MediaBox [0 0 200 300] >>\nendobj\n\
3 0 obj\n<< /Type /Page /Parent 2 0 R /Resources << >> >>\nendobj\n";
    std::fs::write(&input, bytes).unwrap();
    assert!(Document::load_with_options(&input,
        LoadOptions { strict: true, ..Default::default() }).is_err());
    let doc = Document::load(&input).unwrap();
    assert_eq!(doc.xref_recovery, Some(lopdf::xref::XrefRecovery::Reconstructed));
    assert_eq!(pages::count(&input).unwrap(), 1);
}

#[test]
fn default_and_explicit_stream_limits_are_enforced() {
    assert_eq!(DEFAULT_MAX_DECOMPRESSED_SIZE, 256 * 1024 * 1024);
    assert_eq!(LoadOptions::default().max_decompressed_size, Some(DEFAULT_MAX_DECOMPRESSED_SIZE));
    // Small deterministic limit exercises the error path without allocating 256 MiB.
    let mut s = Stream::new(Dictionary::new(), vec![b' '; 8192]);
    s.compress().unwrap();
    assert!(s.content.len() < 1024);
    assert!(matches!(s.decompressed_content_with_limit(1024),
        Err(Error::Decompress(DecompressError::MemoryLimitExceeded { .. }))));
    assert_eq!(s.decompressed_content_with_limit(8192).unwrap().len(), 8192);
    let mut d = fixture();
    let page = d.get_pages()[&1];
    let id = d.add_object(s);
    d.get_object_mut(page).unwrap().as_dict_mut().unwrap().set("Contents", id);
    assert!(matches!(d.get_page_content_with_limit(page, 1024),
        Err(Error::Decompress(DecompressError::MemoryLimitExceeded { .. }))));
}

#[test]
fn distinct_legacy_owner_and_user_passwords_decrypt_content() {
    let mut doc = fixture();
    // Legacy RC4 is only a compatibility fixture, not an encryption recommendation.
    let state = EncryptionState::try_from(EncryptionVersion::V2 {
        document: &doc, owner_password: "test-owner-047", user_password: "test-user-047",
        key_length: 128, permissions: Permissions::all(),
    }).unwrap();
    doc.encrypt(&state).unwrap();
    let mut bytes = Vec::new();
    doc.save_to(&mut bytes).unwrap();
    for password in ["test-owner-047", "test-user-047"] {
        let read = Document::load_mem_with_options(&bytes, LoadOptions::with_password(password)).unwrap();
        assert!(!read.is_encrypted());
        assert_eq!(read.get_pages().len(), 2);
        assert!(String::from_utf8_lossy(&read.get_page_content_with_limit(read.get_pages()[&1], 4096).unwrap())
            .contains("PAGE_1"));
    }
    assert!(matches!(Document::load_mem_with_options(&bytes, LoadOptions::with_password("incorrect")),
        Err(Error::InvalidPassword)));
    assert!(!format!("{:?}", LoadOptions::with_password("test-user-047")).contains("test-user-047"));
}

#[test]
fn application_qpdf_aes256_roundtrip_with_distinct_passwords() {
    let qpdf = crypt::locate(None).expect("qpdf is required for the encryption regression; install or fetch vendor tools");
    let dir = Scratch::new();
    let input = dir.path("source.pdf");
    let encrypted = dir.path("encrypted.pdf");
    save_fixture(&input);
    crypt::encrypt(&qpdf, &input, &encrypted, "test-user-047", "test-owner-047").unwrap();
    assert!(crypt::is_encrypted(&qpdf, &encrypted));
    let wrong = dir.path("wrong.pdf");
    assert!(crypt::decrypt(&qpdf, &encrypted, &wrong, "incorrect").is_err());
    assert!(!wrong.exists());
    for (i, pw) in ["test-user-047", "test-owner-047"].iter().enumerate() {
        let output = dir.path(&format!("decrypted-{i}.pdf"));
        crypt::decrypt(&qpdf, &encrypted, &output, pw).unwrap();
        assert!(!crypt::is_encrypted(&qpdf, &output));
        markers(&output, &[1, 2]);
    }
}
