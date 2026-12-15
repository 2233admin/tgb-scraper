use feed_core::{Dataset, Format};

pub(crate) const DATASETS: &[Dataset] = &[
    Dataset {
        id: "rss-cnbc-top",
        format: Format::Rss,
    },
    Dataset {
        id: "cn-tencent-724",
        format: Format::Tencent,
    },
];
