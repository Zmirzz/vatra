use vatra_models::variant::{RepoFile, group};

fn file(path: &str, size: u64) -> RepoFile {
    RepoFile { path: path.into(), size, sha256: Some(format!("sha-{path}")) }
}

#[test]
fn groups_split_files() {
    let variants = group(&[
        file("m-Q4_K_M-00002-of-00002.gguf", 5),
        file("m-Q4_K_M-00001-of-00002.gguf", 10),
        file("m-Q8_0.gguf", 20),
        file("README.md", 1),
    ]);
    assert_eq!(variants.len(), 2);
    assert_eq!(variants[0].name, "Q8_0", "best quality first");
    let q4 = &variants[1];
    assert_eq!(q4.size, 15);
    assert_eq!(q4.files[0].path, "m-Q4_K_M-00001-of-00002.gguf");
}

#[test]
fn mmproj_is_attachment() {
    let variants = group(&[file("m-Q4_K_M.gguf", 10), file("mmproj-F16.gguf", 2), file("mmproj-model-f16.gguf", 2)]);
    assert_eq!(variants.len(), 1);
    assert_eq!(variants[0].mmproj.len(), 2);
    assert_eq!(variants[0].size, 10);
}

#[test]
fn adapter_belongs_to_its_base() {
    let variants = group(&[file("ajax-adapter-f32.gguf", 3), file("ajax-base-Q4_K_M.gguf", 50), file("ajax-base-Q8_0.gguf", 90), file("mmproj-ajax-f16.gguf", 9)]);
    assert_eq!(variants.iter().map(|v| (v.name.as_str(), v.size)).collect::<Vec<_>>(), [("Q8_0", 93), ("Q4_K_M", 53)]);
    assert!(variants.iter().all(|v| v.files.len() == 1 && v.adapter.as_ref().unwrap().path == "ajax-adapter-f32.gguf"));
}

#[test]
fn unclear_adapters_are_not_attached() {
    let several = group(&[file("a-adapter-Q8_0.gguf", 3), file("b-adapter-F16.gguf", 3), file("m-Q4_K_M.gguf", 50)]);
    assert!(several.len() == 3 && several.iter().all(|v| v.adapter.is_none()));
    assert_eq!(group(&[file("only-adapter-F16.gguf", 3)]).len(), 1);
}
