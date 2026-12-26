//! Voice control: what was said becomes one step after another on this computer. This crate holds the parts that
//! need no AI: the fixed rules, the microphone, and reading and pressing what is on the screen.

pub mod rules;
pub mod safety;
pub mod sound;

#[cfg(windows)]
pub mod desk;
#[cfg(windows)]
pub mod microphone;
