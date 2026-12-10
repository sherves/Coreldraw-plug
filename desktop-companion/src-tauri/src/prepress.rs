use std::{borrow::Cow, fs::File, io::{BufWriter, Read, Write}, path::Path};

use image::{ImageFormat, ImageReader, Limits};
use lcms2::{Flags, Intent, PixelFormat, Profile, Transform};
use tiff::{encoder::{colortype::CMYK8, TiffEncoder, TiffValue}, tags::{Tag, Type}};

use crate::{AppError, AppResult};

const ICC_LIMIT: u64 = 16 * 1024 * 1024;
const MAX_EDGE: u32 = 8_192;
const ROWS_PER_STRIP: u32 = 32;
const ICC_FAILURE: &str = "ICC 转换失败，请检查管理员设置中的 CMYK 印刷配置。";

struct IccTag<'a>(&'a [u8]);

impl TiffValue for IccTag<'_> {
    const BYTE_LEN: u8 = 1;
    const FIELD_TYPE: Type = Type::UNDEFINED;

    fn count(&self) -> usize {
        self.0.len()
    }

    fn data(&self) -> Cow<'_, [u8]> {
        Cow::Borrowed(self.0)
    }
}

fn read_profile(path: &Path) -> AppResult<(Vec<u8>, Profile)> {
    let mut data = Vec::new();
    File::open(path).and_then(|file| file.take(ICC_LIMIT + 1).read_to_end(&mut data))
        .map_err(|_| AppError::with_code(-32004, ICC_FAILURE))?;
    if data.len() > ICC_LIMIT as usize {
        return Err(AppError::with_code(-32004, ICC_FAILURE));
    }
    let profile = Profile::new_icc(&data).map_err(|_| AppError::with_code(-32004, ICC_FAILURE))?;
    Ok((data, profile))
}

fn print_transform(profile: &Profile) -> AppResult<Transform<u8, u8>> {
    Transform::new_flags(
        &Profile::new_srgb(), PixelFormat::RGB_8, profile, PixelFormat::CMYK_8,
        Intent::RelativeColorimetric, Flags::BLACKPOINT_COMPENSATION,
    ).map_err(|_| AppError::with_code(-32004, ICC_FAILURE))
}

pub fn validate_icc(path: &Path) -> AppResult<()> {
    let (_, profile) = read_profile(path)?;
    print_transform(&profile)?;
    Ok(())
}

pub fn write_cmyk_tiff(source: &Path, destination: &Path, icc: &Path) -> AppResult<()> {
    const DECODE_FAILED: &str = "图像无法解码或尺寸超出 8192 像素。";
    const TIFF_FAILED: &str = "无法写入本地 CMYK TIFF。";
    let (profile_bytes, profile) = read_profile(icc)?;
    let transform = print_transform(&profile)?;
    let mut reader = ImageReader::open(source).and_then(ImageReader::with_guessed_format)
        .map_err(|_| AppError::new(DECODE_FAILED))?;
    if !matches!(reader.format(), Some(ImageFormat::Png | ImageFormat::Jpeg | ImageFormat::WebP)) {
        return Err(AppError::new(DECODE_FAILED));
    }
    let mut limits = Limits::default();
    limits.max_image_width = Some(MAX_EDGE);
    limits.max_image_height = Some(MAX_EDGE);
    reader.limits(limits);
    let rgba = reader.decode().map_err(|_| AppError::new(DECODE_FAILED))?.into_rgba8();
    let (width, height) = rgba.dimensions();

    let mut output = BufWriter::new(File::create(destination).map_err(|_| AppError::new(TIFF_FAILED))?);
    let mut encoder = TiffEncoder::new(&mut output).map_err(|_| AppError::new(TIFF_FAILED))?;
    let mut image = encoder.new_image::<CMYK8>(width, height).map_err(|_| AppError::new(TIFF_FAILED))?;
    image.encoder().write_tag(Tag::IccProfile, IccTag(&profile_bytes))
        .map_err(|_| AppError::new(TIFF_FAILED))?;
    image.rows_per_strip(ROWS_PER_STRIP).map_err(|_| AppError::new(TIFF_FAILED))?;

    let strip_bytes = width as usize * ROWS_PER_STRIP as usize * 4;
    let mut rgb_strip = Vec::with_capacity(strip_bytes / 4 * 3);
    let mut cmyk_strip = vec![0; strip_bytes];
    for strip in rgba.as_raw().chunks(strip_bytes) {
        rgb_strip.clear();
        for pixel in strip.chunks_exact(4) {
            // Opaque Phase 1 art is composited onto paper white if the provider includes alpha.
            let alpha = u16::from(pixel[3]);
            for &channel in &pixel[..3] {
                rgb_strip.push(((u16::from(channel) * alpha + 255 * (255 - alpha) + 127) / 255) as u8);
            }
        }
        let cmyk = &mut cmyk_strip[..strip.len()];
        transform.transform_pixels(&rgb_strip, cmyk);
        image.write_strip(cmyk).map_err(|_| AppError::new(TIFF_FAILED))?;
    }
    image.finish().map_err(|_| AppError::new(TIFF_FAILED))?;
    output.flush().map_err(|_| AppError::new(TIFF_FAILED))?;
    Ok(())
}
