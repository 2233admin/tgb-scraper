use feed_core::{Dataset, Format};

pub(crate) const DATASETS: &[Dataset] = &[Dataset {
    id: "cn-nbs-release",
    format: Format::Rss,
}];
