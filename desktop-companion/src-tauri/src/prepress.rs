use std::{borrow::Cow, fs::File, io::{BufWriter, Read, Write}, path::Path};

use base64::{engine::general_purpose::STANDARD, Engine as _};
use image::{codecs::jpeg::JpegEncoder, DynamicImage, ImageDecoder, ImageFormat, ImageReader, Limits};
use lcms2::{Flags, Intent, PixelFormat, Profile, Transform};
use tiff::{encoder::{colortype::CMYK8, TiffEncoder, TiffValue}, tags::{Tag, Type}};

use crate::{AppError, AppResult};

const ICC_LIMIT: u64 = 16 * 1024 * 1024;
const MAX_EDGE: u32 = 16_384;
const MAX_PIXELS: u64 = 80 * 1024 * 1024;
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

fn read_image(source: &Path) -> AppResult<DynamicImage> {
    const DECODE_FAILED: &str = "图像无法解码，或超过 16384 像素长边、8388 万总像素限制。";
    let mut reader = ImageReader::open(source).and_then(ImageReader::with_guessed_format)
        .map_err(|_| AppError::new(DECODE_FAILED))?;
    if !matches!(reader.format(), Some(ImageFormat::Png | ImageFormat::Jpeg | ImageFormat::WebP)) {
        return Err(AppError::new(DECODE_FAILED));
    }
    let mut limits = Limits::default();
    limits.max_image_width = Some(MAX_EDGE);
    limits.max_image_height = Some(MAX_EDGE);
    reader.limits(limits);
    let mut decoder = reader.into_decoder().map_err(|_| AppError::new(DECODE_FAILED))?;
    let (width, height) = decoder.dimensions();
    if u64::from(width) * u64::from(height) > MAX_PIXELS || decoder.total_bytes() > MAX_PIXELS * 4 {
        return Err(AppError::new(DECODE_FAILED));
    }
    let orientation = decoder.orientation().map_err(|_| AppError::new(DECODE_FAILED))?;
    let profile = decoder.icc_profile().map_err(|_| AppError::new("无法读取图像内嵌 ICC。"))?;
    let mut decoded = DynamicImage::from_decoder(decoder).map_err(|_| AppError::new(DECODE_FAILED))?;
    decoded.apply_orientation(orientation);
    if let Some(bytes) = profile {
        let invalid = || AppError::with_code(-32004, "内嵌颜色配置无效或不支持，请使用 RGB 图像。");
        if bytes.len() as u64 > ICC_LIMIT {
            return Err(invalid());
        }
        let source = Profile::new_icc(&bytes).map_err(|_| invalid())?;
        let conversion: Transform<u8, u8> = Transform::new_flags(
            &source, PixelFormat::RGBA_8, &Profile::new_srgb(), PixelFormat::RGBA_8,
            Intent::RelativeColorimetric, Flags::COPY_ALPHA | Flags::BLACKPOINT_COMPENSATION,
        ).map_err(|_| invalid())?;
        let mut pixels = decoded.into_rgba8();
        conversion.transform_in_place(pixels.as_mut());
        return Ok(DynamicImage::ImageRgba8(pixels));
    }
    Ok(decoded)
}

pub fn candidate_preview(source: &Path) -> AppResult<String> {
    preview_jpeg(read_image(source)?)
}

pub fn upscale_preview(source: &Path, min_edge: u32, original: (u32, u32)) -> AppResult<String> {
    let image = read_image(source)?;
    let (w, h) = (image.width(), image.height());
    let ratio = (w as f64 * original.1 as f64) / (h as f64 * original.0 as f64);
    let reaches = |edge: u32| w.max(h) >= edge && 2 * u64::from(w) * u64::from(h) >= u64::from(edge).pow(2);
    if !reaches(min_edge) || (min_edge == 3840 && reaches(7680))
        || !ratio.is_finite() || !(0.98..=1.02).contains(&ratio) {
        return Err(AppError::new("返回图片分辨率不足或与原图比例不符，已阻止替换。"));
    }
    preview_jpeg(image)
}

fn preview_jpeg(image: DynamicImage) -> AppResult<String> {
    let preview = image.thumbnail(768, 768).into_rgb8();
    let mut jpeg = Vec::new();
    JpegEncoder::new_with_quality(&mut jpeg, 86).encode_image(&preview)
        .map_err(|_| AppError::new("无法生成本地预览图。"))?;
    Ok(format!("data:image/jpeg;base64,{}", STANDARD.encode(jpeg)))
}

pub fn transparent_preview(source: &Path) -> AppResult<String> {
    let image = read_image(source)?.into_rgba8();
    let alpha = image.as_raw().chunks_exact(4).map(|pixel| pixel[3]);
    if alpha.clone().filter(|&channel| channel == 0).take(4).count() < 4
        || !alpha.clone().any(|channel| channel >= 128) {
        return Err(AppError::new("云端没有返回带透明背景和实体前景的图片。"));
    }
    let mut buffer = std::io::Cursor::new(Vec::new());
    DynamicImage::ImageRgba8(image).thumbnail(768, 768).write_to(&mut buffer, ImageFormat::Png)
        .map_err(|_| AppError::new("无法生成透明图预览。"))?;
    Ok(format!("data:image/png;base64,{}", STANDARD.encode(buffer.into_inner())))
}

pub fn write_reference_png(source: &Path, destination: &Path) -> AppResult<()> {
    read_image(source)?.save_with_format(destination, ImageFormat::Png)
        .map_err(|_| AppError::new("无法保存本地 PNG。"))
}

pub fn write_cmyk_tiff(source: &Path, destination: &Path, icc: &Path) -> AppResult<()> {
    const TIFF_FAILED: &str = "无法写入本地 CMYK TIFF。";
    let (profile_bytes, profile) = read_profile(icc)?;
    let transform = print_transform(&profile)?;
    let rgba = read_image(source)?.into_rgba8();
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
