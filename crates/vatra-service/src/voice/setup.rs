//! What voice control needs on the disk: llama.cpp, the speech model and, for deciding on this computer, the decision
//! model. Exact versions with their checksums, so what runs is what was tested.

use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use vatra_models::variant::RepoFile;

use crate::models::download::{DownloadProgress, Downloader, Job};

struct Part {
    url: &'static str,
    size: u64,
    sha256: &'static str,
}

const LLAMA: &str = "b13721";
const CUDA: [Part; 2] = [
    Part { url: "https://github.com/ggml-org/llama.cpp/releases/download/b13721/llama-b13721-bin-win-cuda-13.5-x64.zip", size: 229_816_666, sha256: "1ab73f4919e2be50c0320828f8dac306c2c67a162072c9e6bbbc8a147ff14050" },
    Part { url: "https://github.com/ggml-org/llama.cpp/releases/download/b13721/cudart-llama-bin-win-cuda-13.5-x64.zip", size: 426_314_199, sha256: "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba" },
];
/// Enough for the speech model, which runs on the processor.
const PLAIN: [Part; 1] = [Part { url: "https://github.com/ggml-org/llama.cpp/releases/download/b13721/llama-b13721-bin-win-vulkan-x64.zip", size: 31_191_694, sha256: "3f70ff3e095674ff18579206c09eaf1a19f662b59fdea535fca6d7a589bdc2f5" }];
/// Qwen3-ASR 0.6B, Apache 2.0.
const SPEECH: [Part; 2] = [
    Part { url: "https://huggingface.co/ggml-org/Qwen3-ASR-0.6B-GGUF/resolve/b98bf4381df3b400b929dcaff0dc83b6dafe221b/Qwen3-ASR-0.6B-Q8_0.gguf", size: 804_749_536, sha256: "05c9e10cecb37f6fc0cac0e786195dba82f12c15021f0b8a09473dbf3b6f090d" },
    Part { url: "https://huggingface.co/ggml-org/Qwen3-ASR-0.6B-GGUF/resolve/b98bf4381df3b400b929dcaff0dc83b6dafe221b/mmproj-Qwen3-ASR-0.6B-Q8_0.gguf", size: 214_392_544, sha256: "3b5e371a03e7d14bc1b5a66f38ff3c5eec3a99b3f96deb72b3814da9adafb16d" },
];
/// NVIDIA Nemotron 3.5 Decision 8B, OpenMDW 1.1.
const DECISION: Part = Part {
    url: "https://huggingface.co/dbirks/NVIDIA-Nemotron-3.5-Decision-8B-GGUF/resolve/3a8af44e3716e3bf0ee0fc62e019b4cb4a4dab67/NVIDIA-Nemotron-3.5-Decision-8B-Q4_K_M.gguf",
    size: 5_198_393_216,
    sha256: "6b0f24a468fd34aee756f4f85d49f0529c8e41c0633561ed363b5235b2082312",
};
/// Holo 3.1 0.8B, Apache 2.0: finds things in a picture of the screen. Small enough to stay loaded beside the other one.
const EYES: [Part; 2] = [
    Part { url: "https://huggingface.co/mradermacher/Holo-3.1-0.8B-GGUF/resolve/a78bdf3064781ab564fcc7e189bd49765809820b/Holo-3.1-0.8B.Q8_0.gguf", size: 1_082_016_800, sha256: "54b3f4e1c14338e30e2f1e5519013f1f482d414a1df20d53db665720a8494b5b" },
    Part { url: "https://huggingface.co/mradermacher/Holo-3.1-0.8B-GGUF/resolve/a78bdf3064781ab564fcc7e189bd49765809820b/Holo-3.1-0.8B.mmproj-f16.gguf", size: 204_987_776, sha256: "e1df4bc8a7b5f560c22ecdd1d0f3ba78ade62fb37c965b4020b805df1a5231c7" },
];
/// The decision model with room to work. Smaller cards would make it wait on ordinary memory.
const CARD_NEEDED: u64 = 7_500 << 20;

/// What was set up, written last.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Installed {
    llama: String,
    pub local: bool,
}

#[derive(Clone)]
pub struct Folder(pub PathBuf);

impl Folder {
    fn engine(&self, local: bool) -> PathBuf {
        self.0.join(format!("llama-{LLAMA}-{}", if local { "cuda" } else { "plain" }))
    }

    pub fn server(&self, local: bool) -> PathBuf {
        self.engine(local).join("llama-server.exe")
    }

    fn model(&self, part: &Part) -> PathBuf {
        self.0.join("models").join(part.url.rsplit('/').next().unwrap_or_default())
    }

    pub fn speech(&self) -> [PathBuf; 2] {
        [self.model(&SPEECH[0]), self.model(&SPEECH[1])]
    }

    pub fn decision(&self) -> PathBuf {
        self.model(&DECISION)
    }

    pub fn eyes(&self) -> [PathBuf; 2] {
        [self.model(&EYES[0]), self.model(&EYES[1])]
    }

    pub fn installed(&self) -> Option<Installed> {
        let installed: Installed = serde_json::from_str(&std::fs::read_to_string(self.0.join("installed.json")).ok()?).ok()?;
        let there = installed.llama == LLAMA && self.server(installed.local).is_file() && self.speech().iter().all(|file| file.is_file()) && (!installed.local || (self.decision().is_file() && self.eyes().iter().all(|file| file.is_file())));
        there.then_some(installed)
    }

    /// Bytes a setup downloads.
    pub fn size(local: bool) -> u64 {
        parts(local).iter().map(|part| part.size).sum()
    }

    pub async fn install(&self, local: bool, downloader: &Downloader, progress: &(dyn Fn(DownloadProgress) + Send + Sync)) -> Result<(), String> {
        let stamp = self.0.join("installed.json");
        let _ = std::fs::remove_file(&stamp);
        let archives = self.0.join("downloads");
        let place = |part: &Part| if part.url.ends_with(".zip") { archives.join(part.url.rsplit('/').next().unwrap_or_default()) } else { self.model(part) };
        // It gets its name only when it is complete, so one that is there needs no second download.
        let engine = self.engine(local);
        let has_engine = self.server(local).is_file();
        let jobs: Vec<Job> = parts(local)
            .into_iter()
            .filter(|part| !(has_engine && part.url.ends_with(".zip")))
            .map(|part| {
                Ok(Job {
                    url: part.url.parse().map_err(|_| "a download address is wrong")?,
                    file: RepoFile { path: part.url.rsplit('/').next().unwrap_or_default().into(), size: part.size, sha256: Some(part.sha256.into()) },
                    dest: place(part),
                    token: None,
                })
            })
            .collect::<Result<_, String>>()?;
        std::fs::create_dir_all(&self.0).map_err(|error| error.to_string())?;
        downloader.run(&jobs, vatra_models::hardware::disk_free(&self.0), progress).await.map_err(|error| error.to_string())?;
        let zips: Vec<PathBuf> = jobs.iter().filter(|job| job.dest.extension().is_some_and(|ext| ext == "zip")).map(|job| job.dest.clone()).collect();
        tokio::task::spawn_blocking(move || {
            if !zips.is_empty() {
                let part = engine.with_extension("part");
                let _ = std::fs::remove_dir_all(&part);
                let _ = std::fs::remove_dir_all(&engine);
                zips.iter().try_for_each(|zip| unpack(zip, &part))?;
                std::fs::rename(&part, &engine).map_err(|error| error.to_string())?;
            }
            let _ = std::fs::remove_dir_all(archives);
            Ok::<_, String>(())
        })
        .await
        .map_err(|error| error.to_string())??;
        let done = serde_json::to_string(&Installed { llama: LLAMA.into(), local }).map_err(|error| error.to_string())?;
        std::fs::write(stamp, done).map_err(|error| error.to_string())
    }
}

fn parts(local: bool) -> Vec<&'static Part> {
    let engine: &'static [Part] = if local { &CUDA } else { &PLAIN };
    let eyes: &'static [Part] = if local { &EYES } else { &[] };
    engine.iter().chain(&SPEECH).chain(local.then_some(&DECISION)).chain(eyes).collect()
}

/// Whether the decision model runs well here: an NVIDIA card with enough memory.
pub fn local_possible(hardware: &vatra_models::hardware::HardwareReport) -> bool {
    hardware.gpus.iter().any(|gpu| gpu.name.to_lowercase().contains("nvidia") && gpu.total >= CARD_NEEDED)
}

fn unpack(zip: &Path, folder: &Path) -> Result<(), String> {
    let file = std::fs::File::open(zip).map_err(|error| error.to_string())?;
    let mut archive = zip::ZipArchive::new(file).map_err(|error| error.to_string())?;
    for index in 0..archive.len() {
        let mut entry = archive.by_index(index).map_err(|error| error.to_string())?;
        // Never outside the folder, whatever the archive says.
        let Some(name) = entry.enclosed_name() else { return Err("the archive is damaged".into()) };
        let target = folder.join(name);
        if entry.is_dir() {
            std::fs::create_dir_all(&target).map_err(|error| error.to_string())?;
            continue;
        }
        std::fs::create_dir_all(target.parent().unwrap_or(folder)).map_err(|error| error.to_string())?;
        let mut out = std::fs::File::create(&target).map_err(|error| error.to_string())?;
        std::io::copy(&mut entry, &mut out).map_err(|error| error.to_string())?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nothing_counts_as_set_up_before_every_file_is_there() {
        let folder = tempfile::tempdir().unwrap();
        let place = Folder(folder.path().into());
        let touch = |path: PathBuf| {
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(path, "x").unwrap();
        };
        std::fs::write(folder.path().join("installed.json"), format!(r#"{{"llama":"{LLAMA}","local":true}}"#)).unwrap();
        touch(place.server(true));
        place.speech().into_iter().for_each(touch);
        assert_eq!(place.installed(), None);
        touch(place.decision());
        assert_eq!(place.installed(), None);
        place.eyes().into_iter().for_each(touch);
        assert!(place.installed().is_some_and(|installed| installed.local));
    }

    #[test]
    fn the_online_way_downloads_much_less() {
        assert!(Folder::size(false) < 1_100_000_000 && Folder::size(true) > 6_000_000_000);
    }
}
