"""Reviewed openEuler original reporting, not a crawl of the news or blog archive.

Schedule sorted(DATES) intersected with the requested month. Other days are outside
this selection, not evidence of zero publications. A policy or article revision
requires a new human review of rights, credits, privacy and all narrative text.
The 2019-10 retrospective reports September events. The September conference listing
is promotional; the January 2020 infrastructure report includes personal credits.
Neither qualifies as a complete first-party reporting body for this selection.
"""

from datetime import date
from functools import lru_cache
from hashlib import sha256
import re
from time import monotonic
from typing import NamedTuple
from urllib.parse import unquote
from xml.etree import ElementTree

import httpx
from bs4 import BeautifulSoup

HOST = "https://www.openeuler.org"
ROBOTS = HOST + "/robots.txt"
POLICY = HOST + "/zh/other/legal/"
LLMS = HOST + "/llms.txt"
SITEMAP = HOST + "/sitemap.xml"
CC = "https://creativecommons.org/licenses/by-sa/4.0/legalcode"
COMMIT = "1efbf64ab86becc757ab860ab3f8cf220303f30b"
ROBOTS_SHA = "0f04b2e53abf66d7107abd34bb69c04ab7e0421fc37d756dacf7a85b99cd3da4"
POLICY_SHA = "e17dc8df05cb260aaf6fad3e33782b9e432dea416c6b641ef6d026bfccec3079"
RIGHTS = "Reviewed first-party editorial prose only; AI use under publisher policy, not public redistribution"
CHANGES = "Complete narrative, headings and list text rendered from HTML; whitespace normalized; navigation, images and link targets not reproduced."


class Story(NamedTuple):
    path: str
    title: str
    kind: str
    blob: str
    text_sha: str
    frame_sha: str  # Includes article header and any text outside the selected prose, e.g. rights notices.
    author: str = "openEuler"


CATALOG = {
    "2019-10-01": Story(
        "/zh/blog/openeuler/20191001",
        "openEuler 2019年9月动态",
        "community_change",
        "0da86a9f38cb4a1de627b39857944a37db0612e4",
        "c971daae238d74aff2872e32c9ec7fb268e5abdc3ec1bdce1c40abbb2054e08d",
        "eb3477f86c4709020354d7e6e9e122dc28ac5115f6259111de82ffd4161b73f5",
        author="openEuler Community",
    ),
    "2020-09-30": Story(
        "/zh/news/20200930",
        "openEuler 20.09 如约而至",
        "release_report",
        "6605f523389e8c4a963163847493d889fb5daa2d",
        "952ba0caf23c71deb2f615ed241f4c405886efbb57211d7bd6367b3278da2f95",
        "881b861c8d0ec06c058d0e2dc4de7b94ef853075c5aa8b0a522945ee05579bde",
    ),
    "2020-12-28": Story(
        "/zh/news/20201228",
        "openEuler 20.03 LTS SP1 现已发布",
        "release_report",
        "a1c6b6222d8cc9da4bc63200ce00b0f157c15409",
        "911190db7477e3925902dd79dd0d7c19bea2abf02d415206c4977b71388f7fe1",
        "015f4b91c8478a0d9ff4a5cb6136eac0aafe16bd001079dbdf5778bcccdb8311",
    ),
    "2021-03-31": Story(
        "/zh/news/20210330",
        "openEuler 21.03 现已发布",
        "release_report",
        "1b2685145ad38c637b9ea813b1e5da425a60010b",
        "d3422444b8a57eda3a69432999f9296eb5d21f7b38956f234d876276432e5953",
        "ea12049af3e136d7e81092c5fe37aa127fdbaa16e258f7c58733ce25aff1f65f",
    ),
    "2021-04-09": Story(
        "/zh/news/20210409-hangye",
        "openEuler 荣获“中国软件行业优秀解决方案”奖",
        "event_report",
        "5c6899bf75ba33221217bae78cd772e803f90acc",
        "ae58729da6907254ed9ded1cce33b3403d27a050424e3a8679c3465b4e713d9a",
        "4cf4647cbb6c8a554ce6d0dd384074fe8d911097b05efab0386c46df18e9e9f2",
    ),
    "2021-07-15": Story(
        "/zh/news/20210715",
        "openEuler 20.03 LTS SP2 正式发布",
        "release_report",
        "d52657d691ee1535a75016a9c394f86fa55c5dcc",
        "76368e3897fe86f64a5d7f91b170e3d2e790af76f00f6f9b1866e57e66deb32f",
        "4abdf3157b0ea39f2c3d43ccaa7ccd54d43f56e9bc8ac88cc33b9becb2e8b65f",
    ),
    "2021-12-31": Story(
        "/zh/news/20211231",
        "openEuler 20.03 LTS SP3 正式发布",
        "release_report",
        "ccab7b66ab112edf6bf38833f56d82e819a35f80",
        "8fb7ed0c6b21ca07b2f0b74d770dd3be37bf4fd6debee21928cb1ea529bf7cb8",
        "cd6b030253ea68e7111754b1fba10ecad2c29cb60a32ab260c3e553b01bf1eeb",
    ),
    "2022-04-02": Story(
        "/zh/news/20220402",
        "openEuler 22.03 LTS 正式发布",
        "release_report",
        "6ef8ed75f744a798ef763878e51c7bc4b72866d6",
        "1264550cde35df7aa1c1b4795de813a919d0739b9b71cd550aca65a6f5b7764d",
        "56792a317fb171ca20825f6cb0a475b69854a7d8454a4b63dc9f93cc147817d8",
    ),
    "2022-06-22": Story(
        "/zh/news/20220627",
        "欧拉开源社区第二届理事会第二次会议召开，新华三、超聚变和龙芯中科成为理事会成员单位",
        "event_report",
        "1d046256f80431757adef90a567a2b58d0941f29",
        "06417f4868e0eb9c87e128295d500e760601fd4c4eb425dde44f770ffceb6793",
        "4de4f550d33e73fee91cf6659e36d9300091418d8cb082d17738b2b85b314a58",
    ),
    "2022-07-15": Story(
        "/zh/news/20220715",
        "遇贤微电子加入欧拉开源社区，共同推动欧拉开源社区的技术创新和生态发展",
        "event_report",
        "7b9b5f24d14dc1e217093e25d0ab36779f6e9e70",
        "fcec79a87def873b3012e2b0cf9fcefe9bb6586b91c92a1ffc6b7614fabadcdd",
        "8169d06a5cdfaa26347037151b768b0a9e25831b7f3a3e295486a44d0db954de",
    ),
    "2022-11-23": Story(
        "/zh/news/20221125-qikeliangzi",
        "启科量子正式加入欧拉开源社区，聚焦前沿科技生态建设",
        "event_report",
        "c7fa257a8e8b3e43514b4027e06804d4043f1c04",
        "120af7012020f64e4b4737ac6f2ca85a105c1909d78fcfadbbfbc333c79e1022",
        "801b72cd602e0bca93a5821f75660bafad6254dfc5c2f2313f9d5f55349e3655",
    ),
    "2023-02-27": Story(
        "/zh/blog/20230303-member/20230303-member",
        "openEuler 12个城市用户组招募中，欢迎加入本地用户交流圈！",
        "community_change",
        "a14369446cb09c53d69734cfc7816975056e31a3",
        "56aa2b333bf6e54a85f088aff523a58eca6d270e9782de823a1cc9460ed7d79a",
        "f178b97d6034a235887931c84e79fee1dc9c1ba79997eaebdfde725910020d34",
    ),
    "2023-03-09": Story(
        "/zh/news/20230310-RISCVLandspace/RISC-V",
        "openEuler加入RISC-V Landscape",
        "community_change",
        "a9e33a957bd6e743524d5ae660c31baf7241b0ae",
        "a92ced3719eb3bbc90c11365d37976617abe7f33c03378beb6e5d998522d1204",
        "8edf2a5cda042a27d512e3c4377b3e4f002d675b8bfefc569218175942f4f6b2",
    ),
    "2023-08-16": Story(
        "/zh/news/20230818-AWS/20230818-AWS",
        "更多openEuler镜像加入AWS Marketplace！",
        "community_change",
        "50e1f59658a7289d8643540de0d9846518383acf",
        "0de2be85ba26da1602d6cbf1ed2fd4fcce7ae647c1ab0374101bac0e0e4a1060",
        "75dd1b503129a924bf32b04c69c42c56e21a46eda3ebaa424737ab9f7b8ddadb",
    ),
    "2023-09-20": Story(
        "/zh/news/20230922-luntan/20230922-luntan",
        "openEuler论坛贡献值制度上线，送礼物啦！",
        "community_change",
        "e9c27b756e3b2655b554d717c0e1d751811ff93f",
        "d473a47db6312be4127c82a5b7a29726f1b42e97d2d866e22d9607e69093e7dc",
        "d009ea2674b6ed557f81944e30fdf5d201d2d7a277451c184e715f4698b37545",
    ),
    "2023-11-17": Story(
        "/zh/news/20231120-os/20231120-os",
        "openEuler嵌入式OS兼容性技术测评标准正式通过",
        "community_change",
        "dc84371401c6cb86d97154fd754c4f3cc1ebad12",
        "37567aaec14464ecf43cfcbb2a5999d5ae3b8af9a7811f94ff23a1fc018ae374",
        "e5f77dd23b809b4bb97bdfe97e72917de3c4f0b8f4a57eff7a1432052d2d87f5",
    ),
    "2023-12-22": Story(
        "/zh/news/openEuler/20231229-yxxm/20231229-yxxm",
        "openEuler 社区29个项目荣获年度优秀项目",
        "event_report",
        "226292ae5dafaeb859aa1c46c8f2eae418dd7dc1",
        "a50be1071f4e786759037eed942859beb1069f169e572cc2a1d55dec0bafdda9",
        "33ce3729a09cc760dc69b8ca0824c2084c30f2e0a1120b3612063f6656719d8d",
    ),
    "2024-04-22": Story(
        "/zh/news/20240426-nkd/20240426-nkd",
        "openEuler孵化项目NKD加入CNCF Landscape",
        "community_change",
        "05ac76bc0fcc2d84fb2ff05bc4a3c355500a65dc",
        "d641ff52a417ad5ab18dbc03e05619fa1604345e94f68a704ad59b80a9778241",
        "b6bf0436142183b6a129582ff687668948cc79619230888ca8df0c64afc2c894",
    ),
    "2024-07-15": Story(
        "/zh/news/20240719-bigtop/20240719-bigtop",
        "Apache Bigtop 正式支持 openEuler，共创大数据新生态",
        "community_change",
        "f8f87364405a464e5ccd25e6ae19f4afe920c843",
        "2f935e2e7ea2fb606e37a2ac8eb98afdd2f820858561ff4d8a94cfb4e1fc234f",
        "4cc48a47f9c96e65bf4a56e2697fc6db539172ba49d9368727eafc3311c5bed1",
    ),
    "2024-08-15": Story(
        "/zh/news/openEuler/0819-docker/0819-docker",
        "openEuler容器镜像正式获得Docker Hub开源软件(OSS)认证",
        "event_report",
        "689899ca9d220acb4465cd3b71a10be597670766",
        "c7288c8ba83a8a365da9af43618b216a758989594cd29eeccc6cbf1089d8cd26",
        "df70eb7968f6443c8421f7168490d401efad47a660862d8ff3732d487387bcd9",
    ),
    "2024-09-30": Story(
        "/zh/news/20240930-rc/20240930-rc",
        "openEuler人才认证正式发布",
        "event_report",
        "f18767130fa12b716d9701c03be5fb72fb99a1f1",
        "9d7f833023d56c7b843f33ee18d0e10431ae11cfe493bc6e8de8303cf05e6d05",
        "dbc226ae613c3e21688b87490bf88a2b96951717a0a54c8fcf03cb011dbb47a7",
    ),
    "2024-12-29": Story(
        "/zh/news/openEuler/20241227-hj/20241227-hj",
        'openEuler荣获"2024年度操作系统领域国内活跃开源项目"',
        "event_report",
        "0c4f9dda05cb1c50be392e627bb2dc441142536e",
        "5c3ec67030205233cfaa49f71cd0b73e5833dcf4c1d786047c924f26912a77ca",
        "53b8f56e004343547c3076008badacd931d8c2648b20f9c9bcee11576157ef3a",
    ),
    "2025-04-16": Story(
        "/zh/news/openEuler/20250423-2503",
        "openEuler 25.03创新版本正式发布，加速AI算力普惠化",
        "release_report",
        "753bae563597585bb39ac0b81ef023e01ecc1883",
        "936c95336cb1f3f4ed66e13d79ff4a4c8d4f0f659c6a1f14f5d425930b955520",
        "8040fbddf3658697e4cebf0842bad2825fd2981e15d86118f1c882c43d509842",
    ),
    "2025-09-30": Story(
        "/zh/news/20250930-openeuler2509/20250930-openeuler2509",
        "openEuler 25.09创新版本发布，深化全场景创新",
        "release_report",
        "f499bfd2c09be44c081af9ed286da96972454fd3",
        "c54bb630372721cc32bf9ececa7550f00256cbfffcb6bb0e168e3db084d42d10",
        "52bd7dea0aa58890392cda3efdcce80128013ea32106c952267193f4f4164ce5",
    ),
    "2025-10-16": Story(
        "/zh/news/20251016communitystart/20251016communitystart",
        "2025 年度 openEuler 社区贡献之星评选启动",
        "community_change",
        "c7daae708355e091fd93808abedafe5d0705fbd0",
        "98cddb21ffa8307d22de83e55cb7321760c69ede6d78117fe892d34a07d0a8f6",
        "4de58cdd706144817ef41f158af2dd702a3a3905a57ab418495e88253468f904",
    ),
    "2026-01-23": Story(
        "/zh/news/20260123-openeuler-Beijing/markdown/20260123-openeuler-Beijing",
        "openEuler获评2025年度 “北京知名商标品牌”并入选《北京重点商标保护名录》",
        "event_report",
        "ee1f9ab5513fcd1204fe8271b3d68d370cb99a44",
        "72348fe17609d9dbe88fcfedad5081db251ed0b03b1606fcafd1e9a6f5d38536",
        "9adc48fa7cfe85d3d487f48709a725278253042adee0bb91a6fe96338b211ad0",
    ),
    "2026-03-18": Story(
        "/zh/news/20260318-Space SIG/20260318- Space SIG",
        "openEuler Space SIG正式获批成立：为空间智能构建统一开源基础设施",
        "community_change",
        "d81b00c0e9a55291619e3e337c03ff31e57ac7b3",
        "824be7d3f06c82114b34163b5c6a68ca3c99d2f930bc8de601e814a6eda03be5",
        "92e023c986a012df052cddc13c0ecec231b82abccf98de4fc8132eba4400bb0d",
    ),
    "2026-04-17": Story(
        "/zh/news/20260417-openEuler Embedded 26.03/20260417-openEuler Embedded 26.03",
        "重磅！openEuler Embedded 26.03 新版本正式发布：打造首个开箱即用的具身智能OS",
        "release_report",
        "ce1a640e306a2f51e2f6d3730f448e32c4d94176",
        "c9e24272ccb61b0e8e36b607d86f09f64d8171a1025a92527ae0ad76c1e887e2",
        "06b887579017230b2ad32d23f56b91ada93e66ddb62a178498f4570324543d2a",
    ),
    "2026-07-01": Story(
        "/zh/news/20260701-openEuler 24.03 LTS SP4/20260701-openEuler 24.03 LTS SP4",
        "openEuler 24.03 LTS SP4版本正式上线发布，深化AI与全场景创新",
        "release_report",
        "2f566236c343eaa13b5dc63f85201ca3071d0689",
        "0e8a5c38bfde4d6dff41bfd380d5507d74a0e38744a2114c8accd9f353b944b5",
        "0ac876585700feaaf08d6e46d61d28031913b458d79c06e2e81242abf234bb49",
    ),
    "2026-10-01": Story(
        "/zh/news/20261001-openEuler 26.09/20261001-openEuler 26.09",
        "openEuler 26.09创新版本发布，深化全场景创新",
        "release_report",
        "9bc711fa713a57d9be10c88884c71baac100e681",
        "ae269452521ceb6c9c8c36cd7e80b7f93b4075bd940383a60e11cda2ccbf0ca0",
        "f25f82f9d607cd5c162efffb85e64e53b4cb517d367a497769c3c0720802df06",
    ),
    "2022-10-01": Story(
        "/zh/news/20221020-22.09",
        "喜迎华诞，openEuler 22.09 正式发布，与1265名开发者共建面向数字基础设施的开源操作系统",
        "release_report",
        "8ad29a27f60a35d46218717fba235590cde318cd",
        "b3c22fba92f6c4a0aa95cfd38d4989f48f4f7cefdb438627082f00c600b543a7",
        "b6c3a463b3d8cb3d534fe7e45b92bcf972dfdad2b2db8a79a255a1fcc3e76d1b",
    ),
    "2023-07-21": Story(
        "/zh/news/202030721-Ceph/202030721-Ceph",
        "Ceph社区上游正式合入openEuler原生支持，并通过CI持续验证",
        "community_change",
        "010e7017b764a7b94a3789299bbc7b1528c7370e",
        "f7b9fb143263e693d3ba3d83f4fd9fab3954f6e528c8c462867a69a23f0b7a96",
        "554c29e3e4b123ba6c7f4bec21c4edba8f452687b72bf122cc371a1d6d2c57d7",
    ),
    "2023-10-01": Story(
        "/zh/news/openEuler/20231009-23.09/20231009-23.09",
        "openEuler 23.09 创新版本发布，基于 Linux Kernel 6.4构建，深化全场景创新，加速AI训练推理",
        "release_report",
        "11aa05721478e459ca2dac5871e08b9b471c6881",
        "7800b716264f3a36e914645566aa0679f321bc05032d504f460fb1432ccb6b4d",
        "a68a5cda1c3977942059b4d690e7bd6f2da12090505b1e76d839ab00883548bc",
    ),
    "2023-06-21": Story(
        "/zh/news/0621-x/0621-x",
        '加入 " openEuler Call for X 计划"，释放无限潜力！',
        "community_change",
        "97619681967151cd89d1954e03f477aa4ec73504",
        "8788316072981cf270cec1e7325c372f1a5c6122c4e6b640e49e6a829f969216",
        "5cc689a5725ab0b4d7dc01d9fa35f3ea65bb2322c85d8884924cce7dee916fa2",
    ),
    "2025-11-14": Story(
        "/zh/news/20260312-openEuler Summit 2025-01/20260312- openEuler Summit 2025-01",
        "直击现场，操作系统大会2025重磅看点",
        "event_report",
        "7058af93c5db2f3d12b670a0c0c092077a6b6a82",
        "03b312605e094250b6a139c1965ad17270d9dbd11caf8aad6a4486f792f773a6",
        "7a9b7e8aead45e0a46d762fb3e3cc68abfc90be68e2c54c77237b0ef34f46caa",
    ),
    "2022-12-23": Story(
        "/zh/news/20221223-三周年",
        "Celebrating 3 years of openEuler",
        "community_change",
        "7336593136c89745129574aa620372be62142ef1",
        "6d28cdcf24accb89be5b4b15493a3cc7341a89e3cc36cf139834465ad9f3ab83",
        "c1470bcb5031cfd0de018cff74cda2bf319ee347ac716073cc021395c65d128a",
    ),
    "2022-12-31": Story(
        "/zh/news/20221230-3years",
        "Celebrating 3 years of openEuler！",
        "event_report",
        "f15d974d96ad894db29a44d44c839ed65fccf221",
        "b4c4633040ad2a8749c583b97f34105c4864cc0802fc757d5f8986fa18a0e85f",
        "48d279e13394eeaaba6146b817eae9e44fba56be7abb70902d59bf6d7cd09a31",
    ),
    "2023-01-17": Story(
        "/zh/news/20230117-dupmeetup",
        "回顾 | openEuler DPU Meetup",
        "event_report",
        "bdc656aa84808c2a96c03d7524e57400a03ce282",
        "c7c4380431e41661c98a692c1b1b76349cc14d0fe36374541e97a78e03a45e26",
        "ac6b5a81b716eeff205a71db81186c28857e6237166359dbec8d80f5de27f050",
    ),
    "2023-04-09": Story(
        "/zh/news/20230410-RISC/20230410-RISC",
        "openEuler RISC-V 23.03 创新版本亮相：全面提升硬件兼容性和桌面体验",
        "release_report",
        "b34222e2560a58cbfd0a361f22a09e0320c70795",
        "a23aaa7a512e79ddf1e6729b2df9bc846f86b6e00a97f0d2f7dd49bc1e1c228a",
        "696c0d3c4b747bd778a7f007b5f13af3ba73760bdb7b0b5c832ae8ee011b8943",
    ),
    "2024-11-19": Story(
        "/zh/news/openEuler/20241122-czxt/20241122-czxt",
        "直击！操作系统大会2024重磅看点",
        "event_report",
        "362d257f11da4275d50ec39e60f7014a008a4858",
        "f9a1274998787193a95fc588b0cb44dc434a1059e12821b9bb7c133a1f4b39b2",
        "9a17d5a6b2d94ab65f0fe389100b712eaf5da2da0034352182554c9791584493",
    ),
    "2023-05-23": Story(
        "/zh/news/20230529-riscv",
        "openEuler RISC-V 发行版荣获2022年中国开源创新大赛一等奖",
        "event_report",
        "274750729c253e7b193259f25730d1be03f643dd",
        "f06493590c3d6d8433ca25d6ddad2bd07c30d1383dd497b1c5d74bf2661c9216",
        "8f5889b19a992ad3e08dd66c319a6282b2a35c8aee9e6f4f3e5f8bb208643415",
    ),
    "2024-06-06": Story(
        "/zh/news/openEuler/20240612-24/20240612-24",
        "四大升级！助力首个 AI 原生开源操作系统 openEuler 24.03 LTS 正式发布",
        "release_report",
        "679b9e18a4b3984c0c11bcdfdd73c33e9ed621dc",
        "24e4850df88112d7b2bdf6afb7c2ac8e176c108a499b3ddad7f9eb46ae3bb280",
        "89169387665ef7ac21a8afa56242342929589a20daec467f6ce30ac0ba0cf8e1",
    ),
    "2023-08-30": Story(
        "/zh/news/20230901-RISC-V/20230901-RISC-V",
        "独家首发！openEuler 主线集成 LuaJIT RISC-V JIT 技术",
        "community_change",
        "a8cd04b3a7d7285383d82bf2505a5b68eb949bab",
        "9cb8f904d3d45f3116f76f61c181ff513ed253308f6527809607710fcc907112",
        "f45ba11dec3785ea8a0edfb52d99a5b8d2d0ad14ea9d0152d9d7c50c975eef7c",
    ),
    "2023-09-14": Story(
        "/zh/news/20230915-txy/20230915-txy",
        "openEuler 22.03 LTS SP1正式上架腾讯云市场",
        "community_change",
        "ab8e09ae057da70f3524b686bc21e74eb73c519e",
        "146749333a6cfb9effca0d28914966ee9a60b1d146f6a8bb4406661fcc751935",
        "5300584797f197c1f9c1c4fe0149a4927c84d8b77fd7d6929b668773e92079f5",
    ),
    "2023-12-18": Story(
        "/zh/news/openEuler/20231229-lx/20231229-lx",
        "重磅！2023年度openEuler领先商业实践项目揭晓！",
        "event_report",
        "657af2659e73dfba8c3751ccbaa66142bc00369b",
        "1f70f405ed3c0514641f096d96607fc748b4a88852d95d6a0507a33f5abcc593",
        "309a46a5de5281abdc0b32663287f8181c681e2bb2e246383520e4973876a54a",
    ),
    "2023-01-11": Story(
        "/zh/news/20230113-领先/lianxian",
        "2022 openEuler领先实践奖出炉！",
        "event_report",
        "1a99d57ebb433338b1d23be82b54cd8819e25bc3",
        "98e5d9fe52a5fc8ed391d17b835765ae839a65788b394a0ec5a800602c548830",
        "bbeb86b327cae378a76885809237acd791fed6f7fba1003538db87baf9fd2c39",
    ),
    "2023-11-19": Story(
        "/zh/news/20231120-cv/20231120-cv",
        "OpenCV原生支持openEuler",
        "community_change",
        "6291610ed5a3f4ec7cecfcf046df0077fc1eec2a",
        "6b78cf89a0f15f59d022a4e376776e42c76839b3671d8741e1a879d8a68c5b26",
        "d0004dfc5e39e3ee997a82b8cb582b6802b0bfa7c8bcb2436d0f41b6ce4a5cfe",
    ),
    "2023-11-23": Story(
        "/zh/news/20231127-ka/20231127-ka",
        "Kata Containers 社区原生支持 StratoVirt",
        "community_change",
        "d3b315e193c3b5cdcd83f6ad7fd8ee8aa9326b6e",
        "c92c185f1f39f2a1acd1ec50d850e43fe2da4c2b7987a390640e41510ad52a31",
        "2c6172311ea05cbe1a6608c255c977e61f23bf1615a8300c0bfc81a08653f7b2",
    ),
    "2023-02-03": Story(
        "/zh/blog/20230203-luntan/luntan",
        "TA来啦！openEuler社区论坛上线，欢迎入驻体验",
        "community_change",
        "2554df6965e52c2bc8b181ad5c7decd06df7c6a0",
        "61c9f2c9facf090c24b546073d4e0e97a6a790bd48b78c5164e9f4074607ddcb",
        "86ba4c09aab2ec9f0a09a0abc0f766e98423cc529ee7351e5a8aeb6858925e16",
    ),
    "2023-07-26": Story(
        "/zh/blog/20230728-metalink/20230728-metalink",
        "提升速率20+倍！metalink助你快速下载openEuler中的软件",
        "community_change",
        "91aff709391a6351392d34c027634c62d051c2c9",
        "bde82dc72e379418a180354273d34b852f5b9cd37f1704b73e3b1fea5f1c4311",
        "82ad8793dca1d1f25c3564fe010f41d0547aa766b1731f9cc5e07ed2c4841c04",
    ),
    "2023-12-26": Story(
        "/zh/news/openEuler/20240111-ljg/20240111-ljg",
        "openEuler 22.03 LTS LoongArch 发布，龙架构进入社区主线，支持Everything和EPOL软件仓库",
        "release_report",
        "17a8c2ab5bb7246cd819beb8af554d7c4fcd0e86",
        "b4558302626595da49bcda816549d2d11c6f89f0642010e66440c82a77fdab4a",
        "04297836ec9752bfd36ceeb6022f6fe501b9de16363319a0843b8d090765cca8",
    ),
    "2023-12-20": Story(
        "/zh/news/openEuler/20231229-xzx/20231229-xzx",
        "openEuler 社区34位开发者荣获年度贡献之星",
        "event_report",
        "d59f726c95c631af4beaa491e62af7c4b08e218c",
        "421a725df24bd20fb6e368b84f0fd571fb2bc34b99e22df5153f9f24caea7672",
        "970666705c7ae6ce7c7bb7f97a59f2db19285a805400716dda4bfda4893c354b",
    ),
    "2024-03-06": Story(
        "/zh/blog/20240306-lkvs/20240306-lkvs",
        "【创新项目探索】Linux内核验证套件(LKVS)",
        "community_change",
        "9627aa448d486ea8dfe7714425ab92153a07e49a",
        "7f92362c867911aadc58a85eac0e5f96a820ff96faff2370e7cda7c0bb71fd0c",
        "cf9cb921bdb1a48940e97b028732a99dce85eb963493c86cfbd273959b8f628e",
    ),
    "2025-05-16": Story(
        "/zh/blog/20250516-bigtop-manager/20250516-bigtop-manager",
        "Bigtop 与 Bigtop Manager — 新一代大数据集群管理平台",
        "community_change",
        "03161f9bf629e057ade8faa2fcf77714553c24ef",
        "74a263b510122f345f86d1f48cfda5cfb46fe3b6d271300b2164e6fb265bba8d",
        "7d1078a67b9c18896d62c840554fbe38251f5e055ab6f4a7632f079172acfefd",
    ),
    "2026-06-30": Story(
        "/zh/blog/20260630-Agentic%20OS/20260630-Agentic%20OS",
        "openEuler面向超节点的Agentic基础设施技术探索",
        "community_change",
        "d5044a85a7fd803b56501a84625cd10320591eb1",
        "5ffad28ab9956600127c5effc81d7bf773cd4dc11b3054013c1c5bf2bf31a015",
        "0a50d5e0bc2bdfc63472378120a4bbe28d7531bc82301f9be770f4ca590c25b7",
    ),
    "2025-02-06": Story(
        "/zh/blog/20250212-fsck/20250212-fsck",
        "fsck.ubifs 让设备故障恢复率提升一个新台阶",
        "community_change",
        "4359ff39c81fbc9e8b7651cac8856862701649a3",
        "03b48c345060f3202707ca6d888a8041ef6fa51255fae68c858159af7e62e038",
        "74b7874a5291548085c6baa891ec4b22bc4918566f873b0cc5fa2870908bea86",
    ),
}
DATES = frozenset(CATALOG)


def _sha(text):
    return sha256(text.encode("utf-8")).hexdigest()


def _flat(node):
    return " ".join(node.get_text(" ", strip=True).split())


def _one(root, selector):
    nodes = root.select(selector, limit=2)
    if len(nodes) != 1:
        raise ValueError(f"Unexpected openEuler document structure: {selector}")
    return nodes[0]


def _get(client, url, types):
    with client.stream("GET", url, follow_redirects=False) as res:
        res.raise_for_status()
        if (
            res.status_code != 200
            or res.headers.get("content-type", "").split(";")[0].lower() not in types
        ):
            raise ValueError(f"Unexpected openEuler response: {url}")
        # The reviewed pages have none of these overrides. A new directive is not implicit consent.
        if any(
            k in res.headers
            for k in (
                "x-robots-tag",
                "content-signal",
                "tdm-reservation",
                "tdm-policy",
                "link",
            )
        ):
            raise PermissionError("Unreviewed HTTP rights or access directive")
        data = bytearray()
        for chunk in res.iter_bytes(chunk_size=32768):
            if len(data) + len(chunk) > 1024**2:
                raise ValueError("Oversized openEuler response")
            data.extend(chunk)
    return data.decode("utf-8")


def _html(client, url):
    html = _get(client, url, {"text/html"})
    if "</html>" not in html.lower():
        raise ValueError("Incomplete openEuler page")
    doc = BeautifulSoup(html, "html.parser")
    if _one(doc, "html").get("lang") != "zh":
        raise ValueError("Wrong openEuler edition")
    if doc.select("[rel~=license]"):
        raise PermissionError("Unreviewed license override")
    for meta in doc.select("meta"):
        key = " ".join(
            str(meta.get(a, "")) for a in ("http-equiv", "property", "name")
        ).lower()
        if re.search(
            r"robot|bot\b|content-signal|ai-train|tdm-|license|copyright|refresh", key
        ) or re.search(
            r"\b(noindex|noarchive|noai|noimageai|nosnippet)\b|ai-train\s*=\s*no",
            meta.get("content", ""),
            re.I,
        ):
            raise PermissionError("Unreviewed page rights or access directive")
    return doc


@lru_cache(maxsize=4)
def _check_grant(client, window):
    rules = _get(client, ROBOTS, {"text/plain"})
    if _sha(rules) != ROBOTS_SHA or "ai-train=yes" not in rules:
        raise PermissionError("Unreviewed robots policy or no AI training approval")
    policy = _one(_html(client, POLICY), "main .markdown-statement")
    if _sha(_flat(policy)) != POLICY_SHA:
        raise PermissionError("Publisher legal statement changed; review required")


@lru_cache(maxsize=4)
def _news_ids(client, window):
    text = _get(client, LLMS, {"text/plain"})
    prefix = HOST + "/zh/news/"
    urls = re.findall(r"^- \[.*?\]\((" + re.escape(prefix) + r".*?)\):", text, re.M)
    if not urls or len(urls) != text.count("](" + prefix):
        raise ValueError("Incomplete or unrecognized news manifest")
    ids = {}
    for url in urls:
        path = unquote(url[len(prefix) :])
        if re.search(r"[?#\\\x00-\x1f]", path) or any(
            s in ("", ".", "..") for s in path.split("/")
        ):
            raise ValueError("Unrecognized news locator")
        ident = _sha(url)
        if ident in ids:
            raise ValueError("Duplicate news locator")
        ids[ident] = url
    return _sha(text), ids


def catalog(client: httpx.Client) -> dict:
    """Return discovery IDs, never titles, URLs, bodies or presumed rights for new reports."""
    window = int(monotonic() // 60)
    _check_grant(client, window)
    digest, ids = _news_ids(client, window)
    reviewed = {
        _sha(HOST + s.path) for s in CATALOG.values() if s.path.startswith("/zh/news/")
    }
    pending = sorted(ids.keys() - reviewed)
    return dict(
        index_url=LLMS,
        index_sha256=digest,
        policy_sha256=POLICY_SHA,
        robots_sha256=ROBOTS_SHA,
        total=len(ids),
        reviewed=len(ids.keys() & reviewed),
        unreviewed=len(pending),
        unreviewed_ids=pending,
    )


def candidate_urls(client, index):
    window = int(monotonic() // 60)
    _check_grant(client, window)
    digest, urls = _news_ids(client, window)
    if digest != index["index_sha256"]:
        raise ValueError("publisher index changed before date review")
    return {key: urls[key] for key in index["unreviewed_ids"]}


@lru_cache(maxsize=4)
def sitemap(client, window):
    text = _get(client, SITEMAP, {"text/xml", "application/xml"})
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ValueError("Unexpected sitemap declaration")
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    root = ElementTree.fromstring(text)
    if root.tag != ns + 'urlset':
        raise ValueError('Unexpected publisher sitemap format')
    return _sha(text), tuple(x.text for x in root.findall(f'{ns}url/{ns}loc') if x.text)


def _listed(client, index, url, window):
    if index == LLMS:
        if _sha(url) not in _news_ids(client, window)[1]:
            raise ValueError('News publication no longer listed')
        return
    if sitemap(client, window)[1].count(url) != 1:
        raise ValueError("Missing or duplicate publication in publisher index")


def _text(doc, story, day):
    frame = _one(doc, "main .markdown")
    if _sha(_flat(frame)) != story.frame_sha:
        raise ValueError("Unreviewed article revision or credits")
    head = _one(frame, ".markdown-body-title")
    if (
        _flat(_one(head, "h1.page-title")) != story.title
        or _flat(_one(head, ".author")) != story.author
        or _flat(_one(head, ".date")) != day
    ):
        raise ValueError("Unconfirmed author, title or publication date")
    if not any(_flat(a) == "法律声明" for a in doc.select(f'a[href="{POLICY}"]')):
        raise PermissionError("Missing publisher grant link")
    if (
        story.path.startswith("/zh/blog/")
        and _one(frame, ".copyright a").get("href") != CC
    ):
        raise PermissionError("Blog license changed")
    body = _one(frame, ".markdown-body-title + div")
    for node in body.select("img,a.header-anchor"):
        node.decompose()
    for br in body.select("br"):
        br.replace_with("\n")
    for node in body.select("p,h1,h2,h3,h4,h5,h6,li"):
        node.insert_after("\n\n")
    text = "\n\n".join(
        " ".join(line.split()) for line in body.get_text().splitlines() if line.strip()
    )
    if _sha(text) != story.text_sha:
        raise ValueError("Unreviewed narrative or paragraph structure")
    return text


def _metadata(day, story):
    blog = story.path.startswith("/zh/blog/")
    url = HOST + story.path
    return dict(
        key="openeuler:" + story.blob,
        source="openEuler",
        publisher="openEuler",
        author=story.author,
        title=story.title,
        title_sha256=_sha(story.title),
        date=day,
        published_at=day,
        published_at_precision="day",
        published_at_raw=day,
        edition="zh-Hans",
        url=url,
        original_url=url,
        index_url=SITEMAP if blog else LLMS,
        material="full_text",
        body_complete=True,
        story_kind=story.kind,
        timestamp_provenance="Visible Chinese article .info .date, not URL or event date",
        source_commit=COMMIT,
        source_blob=story.blob,
        source_url=f"https://atomgit.com/openeuler/openEuler-portal/blob/{COMMIT}/app{story.path}.md",
        text_sha256=story.text_sha,
        policy_sha256=POLICY_SHA,
        policy_url=POLICY,
        rights_url=POLICY,
        rights_scope=RIGHTS,
        use_status="publisher_ai_training_authorized",
        robots_url=ROBOTS,
        robots_sha256=ROBOTS_SHA,
        license="CC-BY-SA-4.0" if blog else "openEuler AI use policy",
        license_url=CC if blog else POLICY,
        attribution=f"{story.title} — {story.author}, {day}. {url}."
        + (
            f" Copyright © 2026 openEuler Community. CC-BY-SA 4.0: {CC}."
            if blog
            else ""
        ),
        changes=CHANGES,
        evidence_basis="Reviewed publication and source blob; live publisher index, byline, grant and complete text matched",
    )


def reviewed_row(row) -> bool:
    """Validate the retained prose and all publisher provenance before any local export."""
    if (
        not isinstance(row, dict)
        or not isinstance(row.get("date"), str)
        or not isinstance(row.get("text"), str)
    ):
        return False
    story = CATALOG.get(row["date"])
    return (
        story is not None
        and row.get("body_complete") is True
        and _sha(row["text"]) == story.text_sha
        and all(row.get(k) == v for k, v in _metadata(row["date"], story).items())
    )


def fetch(client: httpx.Client, day: date) -> list[dict]:
    """Use the central host/robots-guarded client. No redirects, alternate sources, media or disk writes."""
    stamp = day.isoformat()
    story = CATALOG.get(stamp)
    if story is None:
        return []
    window = int(monotonic() // 60)
    _check_grant(client, window)
    row = _metadata(stamp, story)
    _listed(client, row["index_url"], row["url"], window)
    row["text"] = _text(_html(client, row["url"]), story, stamp)
    return [row]
