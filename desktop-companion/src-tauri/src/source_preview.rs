use crate::{
    host_bridge_trait::{HostBridge, InspectSelectionParams, ObjectType, Selection},
    prepress::candidate_preview,
    workflow::{reference_path, ArtworkSource},
    AppError, AppResult,
};
use serde::Serialize;
use std::time::{Duration, Instant};

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SourcePreview {
    #[serde(flatten)]
    source: ArtworkSource,
    preview_url: String,
}

#[derive(Default)]
pub struct PreviewCache(Option<(Selection, String, Instant)>);

impl PreviewCache {
    pub fn clear(&mut self) { self.0 = None; }

    pub fn selected(&self) -> Option<Selection> {
        self.0.as_ref().map(|(selection, _, _)| selection.clone())
    }

    pub async fn inspect(&mut self, host: &dyn HostBridge) -> AppResult<SourcePreview> {
        let selected = host.inspect_selection(InspectSelectionParams { export_reference_png: false }).await?;
        let source = ArtworkSource::from_selection(&selected)?;
        if let Some((previous, url, created)) = &self.0 {
            if created.elapsed() < Duration::from_secs(30) && same_bitmap(previous, &selected) {
                return Ok(SourcePreview { source, preview_url: url.clone() });
            }
        }
        let current = host.inspect_selection(InspectSelectionParams { export_reference_png: true }).await?;
        let exported = current.reference_png_path.as_deref().and_then(reference_path)
            .ok_or_else(|| AppError::new("无法读取原图缩略图。"))?;
        if !same_bitmap(&selected, &current) {
            return Err(AppError::new("选中位图已变化，请重新确认。"));
        }
        let url = tokio::task::spawn_blocking(move || candidate_preview(exported.as_ref())).await
            .map_err(|_| AppError::new("生成原图缩略图失败。"))??;
        self.0 = Some((selected, url.clone(), Instant::now()));
        Ok(SourcePreview { source, preview_url: url })
    }
}

pub fn same_bitmap(a: &Selection, b: &Selection) -> bool {
    a.object_type == ObjectType::Bitmap && b.object_type == ObjectType::Bitmap
        && a.shape_id.is_some() && a.shape_id == b.shape_id
        && a.document_id.is_some() && a.document_id == b.document_id
        && a.page_index == b.page_index && a.pixel_width == b.pixel_width && a.pixel_height == b.pixel_height
}
