"""Checkpoint only publisher header metadata. A dated candidate is not a cleared article."""

from contextlib import closing
from datetime import date
import re
import sqlite3

from history_openeuler_dates import DATE_REVIEW_COMMIT, INDEX_PREFIXES

# Original and rechecked prefix receipts. Only these six immutable NULLs are affected.
_UNPADDED_PREFIXES = {
    "13166a4a21a142fdf375eeaef5d20ae87d912b41b0bb23a2ed290ed62f1b8cc9": "5fce3bb6f1777c3c7ff4407c93a656242430eb156f3cf11efb2951b0ec412b11",
    "ba8cea2c790caef9674cca4056ef04c8868e49c58f3fd0907c7f19618c7c7e4a": "39064ebf25d677459bd2527c9b4a12f88394bc9896a0ac80ee1193f73823eb4b",
    "e7b508e71afce071cc04c03b00e9e7f065f0be399c7e78534117b1e04b21e181": "ef49a0c369eb053fcd97369b98f486252f94589507bce3d4f075f1186aa9261c",
    "e82fac39049457a3d4da6581279d386b0ba878c0c2631debef34c06285880804": "9ec4aa5aacf4aeedf9be6464194f7a24c9886ebf9a2fd14e8c6cecdfd76d596c",
}
DATE_RECHECKS = {
    DATE_REVIEW_COMMIT: {
        **{i: (p, p) for i, p in _UNPADDED_PREFIXES.items()},
        **{i: (None, p) for i, p in INDEX_PREFIXES.items()},
    }
}

# These decisions apply only to the reviewed source revision, never to a later version.
EXCLUDED = {
    "1efbf64ab86becc757ab860ab3f8cf220303f30b": {
        "060eb157635aa7f9e348a63e5a6d5e224348981d4f6afc5143abfa260b8810b9": "contact_details",
        "04fdf00be9fff528902f9b04e60f9d774984c2e6e0ed01bc637489676d3e628b": "promotion",
        "068216a496b021bbaefb9b3cc717a406830e5889d748d144e6815b2d75315f5a": "third_party_remarks",
        "02fc424ad88c32a73e81826195a60b87ba59b72c5eb8c20f88f8b6d50d56745e": "invitation",
        "1b651bec96895dbf3c640043a41129f8faf4f988acb303fdeeb9183bcb71fed3": "contact_details",
        "1025000f3607a19fe237ba3ee0c21fa3ea2459343d1bea1b7775ba1ffa93323f": "contact_details",
        "13d04a2a06651769c372d4d01e20dc5099a1bb40af326f74f9e057f6ea050829": "contact_details",
        "2c478f2418111d63d6ec5a7a38f92a5115967c5f5b34f89d25ddc5ad37cb4e20": "third_party_or_personal_material",
        "3c1a94f0325f27943abd6042708c9c48121c63732daa8d0c348e2010aaaf483c": "third_party_or_personal_material",
        "2b39fbdfb96bc6b7c429929dd78bb6e9586d59672343eaa7e2290c22c3434713": "third_party_or_personal_material",
        "0a06deebc38acb8a6557242ac334802713ca90e176bbdde7d9afbcf12b489e51": "third_party_or_personal_material",
        "14df21bbf9ae4fa06243292e8d033605589ce94b14b36fe25df994f1026ea5f7": "third_party_or_personal_material",
        "0b1a866088fa0108699567a971019fe06e885de5383445c9639e2371e21a20e2": "third_party_or_personal_material",
        "32b1b670d522d0315d5904bea33ff3b35d0eb838bec1562e535c608633739b1e": "third_party_or_personal_material",
        "356f66307dfa32eb8d68ef79d52ede4f02bb1d2a84391efe0d5f3d8d6b42fcb3": "third_party_or_personal_material",
        "399bb4d1f4d921401975e283fa485e7b6463e4b62414b1fbbbcfbc19b29865d1": "third_party_or_personal_material",
        "2fac222bce816fe61337a790cac463077e84dfce6771fbfaeb906ac432345438": "unresolved_partner_rights",
        "2665de56927970f9a9c472ab883b0dbf03479d701613e9e16cfabe621d56ebb9": "unresolved_partner_rights",
        "36f573b9bf4ef031aee848263a1dd98ca4e241e270a3b796845be02ed2a0884c": "third_party_byline",
        "11651f40bbc05dd105d4370f4df7e6af1f95df5cb494c3f675aec60ce148087a": "invitation",
        "1765431bce619fbbbcffb26394e9a1373ee26cc345ef445b68c0320615dec27d": "invitation",
        "246bc24f4f6d53ac9d16fb0b5a3c6b28726fe13ab7533838da49d292232e1f45": "invitation",
        "3c2c2d653b7bbcc5e2352f5b07ea6f217da00e2416fbfd95d8ffd5362a6c1d9c": "invitation",
        "2b97623343347c25904c5f11b0b73e9f6c77be0070587c9a7c6c07b715b15c43": "invitation",
        "196058d1cf7a3247eedcea84b13bdb04b01a848022623ba1f329737c831ccb33": "no_narrative",
        "1ca85167853d895170583c69efeebc4fcdf553522e068106984cbad716fbcc15": "no_narrative",
        "32887ab6d6c47b252d24bd9f471ac03367e65a2d639b78e10d8b5765fa2129e0": "no_narrative",
        "441a98b5f40bd318e74cea3f0743742bbded96745e4b68a11e152f02b898a318": "third_party_or_personal_material",
        "4fe5bd551b5d6c906a330a7f68344893790d987d61709e57481c082fa3cecca3": "third_party_or_personal_material",
        "85727e5c6826b6db5c668d7d851bbda47a5d44af8a9a3f1d55b050d5bf7b81b6": "third_party_or_personal_material",
        "69ead5fa715b6b62381433bed7bcb5178ce34895c84f4a0bb68845ca955e80d2": "third_party_or_personal_material",
        "4825a718dbfe756daf9ba71c1ae1d9b1fe4fa8ae0715cf176902ee6c173a4e52": "third_party_or_personal_material",
        "4973874857470cc2ef48caa9ab2f38dc25277d62e6b68352769a73158b29a66c": "third_party_or_personal_material",
        "523b0bd09e01ef3a04100f936212ec5bd7e6145da87a14fe910a7e616eaac90a": "third_party_or_personal_material",
        "622c60f8405afe1c2ccc709a0d4e7a47a42ffe94ae2d0701ad03e531666dd91b": "third_party_or_personal_material",
        "684fca29ac6af73e0e5b48bed30c84e093c251f5102114026b16b9bae87e0c34": "third_party_or_personal_material",
        "78287ed0efcee9586fc9ce8571ac6d09ff5186c8e560d262f11cd71278c9406e": "third_party_or_personal_material",
        "7fa7bcf4b0f3b8dcea2c3ad7dcce7a03f54cd135d8acd451db10000c22e4cc73": "third_party_or_personal_material",
        "826056d9c62837843c9d1592ca37a86b3463c30fd4d3578ff7b4c8b001dad01a": "third_party_or_personal_material",
        "5428ab3e9715b9d3ad450084d0e5c3f22128f8ddf1bf87ae6e23feae4e678a3f": "unresolved_partner_rights",
        "40821beb0b7438ae36f7dd7f4485ae7efccfe9fa0938c58d6b569d557feb521c": "unresolved_partner_rights",
        "4305acb47e3229c1866982e25ed6bd82bbe4b3755a9d418a80593b8bf78250bf": "out_of_scope_or_contacts",
        "5fb1f1dfdb138b2f0017f84225ccb2290db750cb82356909ea5b7ad681fb6784": "out_of_scope_or_contacts",
        "6f81f19fdfe9a9a1a8e2352dbf501de7d674822368a7d4e6b822085367758326": "out_of_scope_or_contacts",
        "4a84c42936b5f7303d31c6027813990237fe16bed7c1b55fa93d6c7addb6c9ae": "invitation_or_promotion",
        "7340774a3b9fb650bd1178337cb9f0516883a1c96b22fc20d7cd5fb7596f5bc7": "invitation_or_promotion",
        "4113c48216bda8eae579b84fd3e8f4b65c9168de78589137dec1893b80d7228d": "invitation_or_promotion",
        "4a79ded120afcca3e12e7d00e18e65bb899119923fd856ee4ce29608fd125cd4": "invitation_or_promotion",
        "4d67b4049704697f727f28f79b4ab28b5ab9c33247a5b37486785c2e2d78e83b": "invitation_or_promotion",
        "64657cd653d0b6b3d8542772fb0c252eb42222713299ee612b6cad8d3facc687": "invitation_or_promotion",
        "8caf30229a015a056eba7c82070d4f0788148d28544f540c6e8a2fe1b44ce677": "invitation_or_promotion",
        "5352ccd9f1eb35bea044397962e3e25571816a6d76a639492e836daf9b24d1b4": "invitation_or_promotion",
        "7d45abbac8029c2c5fce41de7092d78d0eb7715c8356bd9e6de2a206f4166964": "invitation_or_promotion",
        "68edaa5b02f91b3ccf92c4898b1ac2c2a023c275db6d431e32547987e04b3bcf": "no_narrative",
        "42008efb7eb182241955e5f6c19a1c098285a0861b3a6c6d2e89ea85fc22a3dc": "no_narrative",
        "8b160a133a757f1d7bdc1caddc644bed5bdbbac5f5ac4277787ae16a98393964": "no_narrative",
        "7e3a2a7fa367dcf9d67a4e8cccc508ac7e63d45bb248774de7396877f5e93397": "invitation",
        "884de6b40e80ff2c1358cbdfbc26a51c95ff2cffcc0e512a0c27a7b192b00b5f": "unresolved_partner_rights",
        "44527a322b515fe01fe3db018658df57867e39c005d8c9ab71d3a2fa9a83c775": "invitation",
        "380cc2d60ec226de31ce769984b20cabf886a08974d56df538bed92701b9282e": "no_narrative",
        "a2f84dac28356f278081ae1db8abb2c2329271ad4ece478690be9dcf63fa8c23": "no_narrative",
        "06ce1c3c71bf5676a32abebf346f7d5dd3107ac4ba036808f3a9351a792567e6": "no_narrative",
        "0f174790b20e166821cb1bf67960fdb72e82c0694bac92930ca5a6af5354e32e": "no_narrative",
        "21741f8d07963193456db06ecb4b1b6e733eccc56656fcf8f344c2bcac8a334b": "no_narrative",
        "37884ce76a0f6a96de7d065cfdb995123a4ea9f170fccd1384da019df1f9b3e9": "no_narrative",
        "1e5393606998f7dcabd1ef806948ccc7edbd7aac784aee3fbd6f5b10dc2b63ea": "invitation_or_promotion",
        "67baac914b597433da620e10211969754b0559a74305c4a5ce3ddce4299ebc9c": "invitation_or_promotion",
        "b4e2947855ef7a6fd8b29debc4a72621c1a7dc13cad33deff814fea05e735d17": "invitation_or_promotion",
        "bc9411b09157519194f2421fa90c85788837fb6ea26a9bb58343fd1763017b35": "invitation_or_promotion",
        "1bb63341bc5bc223f5c7f87b329d7469a1eeecc25bc2e4ab8f16f4332b2ba68e": "invitation_or_promotion",
        "322572338ee08d6b9b47e9eef879f75ae060d2428704804aa69a1fe61d5a443d": "invitation_or_promotion",
        "551ba26f35cd23170a3203819a9b45b2e70353c0df816bfe65b1e928f4476086": "invitation_or_promotion",
        "617132ee1de58f6aa326b99145778b2637560e52fc7ab243f9eae4df36499d19": "invitation_or_promotion",
        "92a322bbea762767bd62287fb8f325dca79e702d5c95a66c6146d1c0ae9f607e": "invitation_or_promotion",
        "081fb99c1ed106a4aea71081e961edbeeb65ba2f9ff6cb0e1c7d9087787969bf": "third_party_or_personal_material",
        "50e816bdc808778c31b020924c5664038bc23bf1451ec95dd501c814d6bb7574": "third_party_or_personal_material",
        "a0f22b2b0113b0005f9d955b932199a37e33392e5623a037ff7a7310f79cdf66": "third_party_or_personal_material",
        "a3c9ac3927af0a1f902456f5b3c18b6cb4ea92965e174ff1e0cb927eca5f45a8": "third_party_or_personal_material",
        "a9cb2f85442968ce21cba10165614f1a7f6bf1032134323c705a99d0f7bddb05": "third_party_or_personal_material",
        "5711260f63b557430df7c3dcc15ae8b147864ab023bac205d574d9609758f309": "contact_details",
        "c3ee2b5a0b9f4b1fab321ff4dc20ece9633d8f23ff66d9fe7685a19813df161b": "contact_details",
        "c315e3ed79eb0e50b4a60099aaa96f8a12a864a899c7b457f221559202a9a5e2": "incomplete_narrative",
        "bd60bf04f2e15bfcdd9aae889a669436b0539b2a1699bbff1e0dbcb4aac59532": "personal_material",
        "c379ca71d4483c0a00ab8649e0f0d2fa5d97abf39b6abc46e6737c34858e0b7b": "personal_material",
        "5311f21951151d5e0f78a5006b4e5038ca698bd5d202daf124962b1d773acc69": "personal_material",
        "9c3e05d04b81934d8b1618adc7a011e8e8272f5660e43144953b62a826572d86": "invitation_or_recruitment",
        "c746562c147ca9c66e08a2de2c0ea1290d5db8e310cfb6438cfa278d99c128e0": "invitation_or_recruitment",
        "ac12cb75123d517ab0acd0a6eb59da3518937ecb55c9318ef01da3832403f71a": "invitation_or_recruitment",
        "b58710573967441362e5f510f5952a88f77fabf9bfc1f75dedb42b586c7be470": "invitation_or_recruitment",
        "0c94de98216b290b627b767378c4917fecabb35784079b31ed0e774aa9db6d35": "invitation_or_recruitment",
        "c450aee69a4dcc49fe79465fa9e725c1539af31d0a63a1022c02fe3447f2de98": "invitation_or_recruitment",
        "36f73f53025b4065e5a7639bc18129145a84223fdc3fb396d35c79a43b4e981e": "invitation_or_recruitment",
        "47a6be2351df5d8ec165c9b74a83233278d4e28bbb9c6de0f7b7d7413a6a6a8c": "invitation_or_recruitment",
        "495d85dc588b992cdb516b1b5312049b040432d2b383f4c15673b896530d24d9": "invitation_or_recruitment",
        "8033ac060aa8bf375da51383f482c1e227323318a185550173013c8f1b59b7e6": "invitation_or_recruitment",
        "930f62b11efe8e136758865b860cfab75492136080bac431e48e3008574e109f": "invitation_or_recruitment",
        "a810cfdd5e0f143829be6ac4c4d6664978130ffd8677a4861cbb8be9e935b9e2": "invitation_or_recruitment",
        "ba348de0d04da1c62f9ce7303ad13e7acf042b6499c792732023400a2d542cfe": "invitation_or_recruitment",
        "c43e26011e1914c4ead83f69d4ed9e6b354a9fd06efd08e00bcb486ae9ff2678": "third_party_publication",
        "3851aefba2bb2ca44b681d5b4b0532262964b5dad228e4a2ad84741e1a84eccc": "no_narrative",
        "6eaf674739b9bee2a1e84a2f2568a2436c42f250c244c9685f3afbace84a38c4": "out_of_scope_topic",
        "8c569ad8f2ef2509036cb2338165f6c0617a7c0d7d20ac20025b29157c39b341": "recruitment",
        "242634716ad2d65efc0ce4e364014340fe652bafbdeb7f93df724bff3bbadfcf": "technical_explainer",
        "7b5fcf7ec90503f44c7ac2498031ed724f05af8af54a37f18fc6da2b7a1d1fd0": "technical_explainer",
        "e46ec0664f569e8f882e6935f6573a204cc88beb281983a415a9596a48da7357": "invitation_or_registration",
        "d66c9cb10506bebe3a1d34f98f338826a40a2cc1208e44f8ed1af60622cc450c": "invitation_or_registration",
        "2e9a753f64591823921701fbb70c3e47db0135a84006483ff4d688e2c0b1ccea": "invitation_or_registration",
        "4036a121779cda0f821934b68a3781190cb510668eaec6a949d3f926f1be49a7": "invitation_or_registration",
        "52d3a6f93f19cea83566adb35437566a480c3e7fcfb209926ff37295c836925d": "invitation_or_registration",
        "d14228ed4323a9b269937ae4837c7a7845a75d206ebd157311a6c59ffc28c9d7": "invitation_or_registration",
        "286b63b7bfe8c1dd4777abc28b5d8fc39f9680aacd13a54c7962be47ebdefed3": "invitation_or_registration",
        "9894265af3674ac0a42806e7586a1793b53775938e3951a8935a0ee7a9434b72": "invitation_or_registration",
        "a9f9953fa232e7ee07527a9c274b25732ac7d99f36346f3b6534902dd07fa2ea": "invitation_or_registration",
        "20315916174857c0c371c21bb98646c98eca7eb2c185509d012ac571382c6945": "invitation_or_registration",
        "3a8d06caabe12ef03d964f9ae40337d5183be72b97654f627c4508583f488358": "invitation_or_registration",
        "d00a53273aae80c0b7f1dccf78d24dcef8771b7027561411fa11368e5a637bec": "no_narrative",
        "e6fb5b296f329097ffd9169f74d4842fe74042bff8d7f41744f6843732d70779": "no_narrative",
        "f94ac61bc9b2300ab0812623fb4e803deee30295df788d05cd23ac569c668161": "no_narrative",
        "de6c3334e6d22362632fe01a8c82a8eadd9cb3187d4d869441a69182bedfcaa3": "no_narrative",
        "1b847ffb468266d86b588b4df66258eca893fc7f65d5813b1525496baef18c69": "no_narrative",
        "1fe9934351e023859a027df5e13863714d112e4bb9db38846ef3493fc2ba1496": "no_narrative",
        "f00fb3e4172c54e60ff2d85d698234f2893670991ca64814ef629c997d9798ee": "no_narrative",
        "432e079e8837a3de03b844d54af56c2b4de7ee813921334df578f928102c9d98": "no_narrative",
        "cab3de36ed755194adee14fabe99182ec1e8c5247b547937fc601a8401ab3e84": "named_participants",
        "f2eb58806c976f37bd3b605fbc460ed180175d4d07944df5f14a58d032bbe22e": "named_participants",
        "f3d0d17cadf32f5d86aad570b4d991050b32cd6fab33e84e4a127adead8e08f7": "named_participants",
        "bf515e6516b3aac800d033b821761e20a8bfca07b39493ac5260e596044f87e6": "named_participants",
        "e7606373ba211e7fceb1a990bff91bf0adb2c265d8cd523aa3d461a834465a0a": "named_participants",
        "6096644b1efcb276c9efa0fd784c2b9d943009acf55aa1894809bef08f5a9dca": "named_participants",
        "82277df15760f4a442defe3520e2462be88e48946f70356050ace1d93e235613": "named_participants",
        "a962fedcc705fe832ad97d40a950100bb180f6baccb2f1e35c43b94798246059": "named_participants",
        "cd9731293795edb6bd526ce3f7dcccf892461f3e3f2df8c0a91ca198ca938825": "named_participants",
        "6e254c6da2bb8929adb189b1fa7f91abd7c390d030e821685be4346b7fe15d2e": "named_participants",
        "d46718fefea6ef1b6d3f9ccbba4a8dcad4b0d8ef483a9881beebf8094ad34f16": "named_participants",
        "1bf7093c2b216f8a96a40e8018fbabfb6acf93a9d9ecdb04c29f6e0aa164e110": "named_participants",
        "52ed6bf5c479ea4309beb7b0857c2479aa29ef9017075e03afe254f687172214": "named_participants",
        "54266c62ea49435ae121282f0a20163d521b1d6b8e0bf283498fb303629c66ce": "named_participants",
        "9c5e665ad363dee984e2946b862debe95b0e88e30b134c99cb9d186b2f547e69": "named_participants",
        "f0de03e4261c00cc2cc65b9111cdbf90e72f8a0175420244f2eb6db37fb38d91": "named_participants",
        "d87ca4feda1b0d6787b38db76a3770f5f6c80bb38b3673eddea64744f579846d": "promotional_poster",
        "dede292e67cafbfcbf4358a686dc2242876e2d7b0116e78dab226182aa9b22f5": "speaker_address",
        "46ab1b5abe7035bb7b7fa23259e321250a77af6f9af2909d190c9ce11c2a534a": "chair_letter_not_editorial",
        "08554dac0c2007c409a3b361b08a8988f51313273cc612d7ff75bff3b241e82a": "contact_details",
        "c841801803666a224f98cb1517fb8a0c30f68a1246a7f32cb6d919d2ea7fd7f7": "contact_details",
        "3aab2a4747aae604aae915fd69c6733c006b01e6f913e30f7fd9664de7571aac": "contact_details",
        "9af078a3eff245f6625e2abb55a73c8b85059e58318ade347738fcfe647bf3e2": "contact_details",
        "d5071ad14e196d546f499fdde5a1088dd4c02bb1b2b78a2600571a0f9644afc6": "contact_details",
        "9892353a5447677bc95b06a43ae9a6b836113a9704b5c4e58fdbce276f1df8ce": "contact_details",
        "5857bef3a1b4d5908bc2d175fd8c497193f998090490262553abf92ea87adc22": "contact_links",
        "8d8779d4642aa7a9eba79f2d3596fe76f0f7020267cfdf3af85fe16d13d9a1ce": "out_of_scope_topic",
        "176162930f6ee2b1c0c71ae57d54c5ed71b7af1ba7a565e7da3023a200856e4e": "individual_prize_winner_list",
        "a9b4ba757a5a372499c6d81558b212efd45a2904f354e3886f0f6f9c939daf37": "event_registration_invitation",
        "86dfcf37868f2e819de31f0405cb11170ecbac9bb89b3943d02058764133276e": "event_registration_invitation",
        "a23ba51384d01f39d97edc0cd01d2c736ad5bf1015d73f70d7a833038b44363c": "future_event_preview",
        "f03031e34bc0145944fd7ecaf367391fbf25b747ea0ca59ba9a698d2c21a1efc": "future_event_preview",
        "48921ade12b7561934a4923cfdb78f6470dc30e3976b41bcda6c38a8308782c5": "future_event_invitation",
        "a711e2fcc3df593aeddcd921c74b3e02fd834dfd71fa9971ab354879c00f1e86": "future_event_invitation",
        "cb69896a05a5f12018d347beb836e1541828e49e909b3bb9d8c833a582a013bc": "call_for_submissions",
        "6e413900418bf114493a990e63bc2da4ba9b40ada83ad09678e56d6b0b6cd780": "future_conference_agenda",
        "1d0da7470451b4b0687853af1a2e13cf904850f1e16d7ad6883180de9e11c5f3": "image_only",
        "459a9a24d46be5abfaf042529dec5c6d832f317d45d68557297f3c2d1db5ed30": "image_only",
        "dccd5bf38d20b3e232d3783cc0f182c88eaf81dcc44e52e8854bda977674b23a": "out_of_scope_topic",
        "cc4ad446fcb8f6900e3b9b8c33cdb74166c8d00976a7d621aad03cc4e91d0497": "tutorial_livestream_series",
        "d0652438b8ea8086698a177834aa8436697a41bbd456b8b5f8f2b16cc40a2306": "individual_profile",
        "d982aac6dde1c69c1853537bf43dc180109a14478e423a829d986fdab09f0ccd": "external_individual_byline_and_selected_partner_speech",
        "ca0fdebaa3bbd6234af36e85ba6b5b748338439465f5ccc6e50450655789bd99": "booth_invitation",
        "d2ecbeaa4799bd3ed1e61c89fa07d680d3507119862ffe3cefa8a5be9944be12": "future_forum_invitation",
        "d2fd8021eb5c47eb87499cb2b50c4b2f0bc7ec34f4c17789d9633a3277a95609": "visitor_guide",
        "e0becd01c865f399c531ef886fec0d29034e183516c257f593dc1d732767f677": "future_forum_invitation",
        "f26ed70b88e5236c03e55b1b0636263d69a9a47643267c1d9367a0560c7f506e": "booth_invitation",
        "fc376756ade8e5261bc1df207588b652ceebf702b459fcf500b9ceb35ba6d3fc": "registration_solicitation",
        "fed0ad38ce2c310a1057688d7af03e0539ae55e13b6d424c47a747a42d7f8521": "individual_maintainer_roster_in_complete_text",
        "ec8e7d94b90d599bc869541ac009bcc67a863e1d156bdcb6ceb30d3e60044844": "identifiable_individual_in_complete_text",
        "f56fffc6caed405345574a3d3e21490653470900eb41245ebba03c6ba6f404ed": "student_project_recruitment",
        "d768a20bd4365b406ca4fa0aa427c30cb1356856dd76a3963d2eb9b7e2b1fad4": "credited_external_newspaper",
    },
}


def resolve_batch(
    path,
    client,
    urls,
    missing_months,
    commit,
    *,
    fetch,
    budget=16,
    train_depth=None,
):
    if budget < 1:
        raise ValueError("nonpositive header budget")
    with closing(sqlite3.connect(path, timeout=3)) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS headers(id TEXT, revision TEXT, day TEXT, prefix_sha TEXT,
                      PRIMARY KEY(id,revision))""")
        headers = {
            i: (d, p)
            for i, d, p in db.execute(
                "SELECT id,day,prefix_sha FROM headers WHERE revision=?", (commit,)
            )
            if i in urls
        }
        # Never replace the original observation. Apply separately recorded, pin-specific rechecks.
        db.execute("""CREATE TABLE IF NOT EXISTS header_rechecks (
            id TEXT, revision TEXT, day TEXT, prefix_sha TEXT, PRIMARY KEY(id,revision))""")
        specs = DATE_RECHECKS.get(commit, {})
        retry = {i for i in specs if i in headers and headers[i][0] is None}
        for i in retry:
            if headers[i][1] != specs[i][0]:
                raise ValueError(
                    "original header does not match correction precondition"
                )
        for i, day, prefix in db.execute(
            "SELECT id,day,prefix_sha FROM header_rechecks WHERE revision=?", (commit,)
        ):
            if i not in urls:
                continue
            if (
                i not in retry
                or (prefix is not None and prefix != specs[i][1])
                or (
                    day is not None
                    and (not prefix or date.fromisoformat(day).isoformat() != day)
                )
            ):
                raise ValueError("invalid persisted header correction")
            headers[i] = (day, prefix)
            retry.remove(i)
        batch = sorted(retry | (urls.keys() - headers.keys()))[:budget]
        for ident in batch:
            row = fetch(client, urls[ident])
            day = row["day"]
            prefix = row.get("prefix_sha256")
            if (
                row["source_commit"] != commit
                or row["state"] not in ("dated", "unknown")
                or (day is not None) != (row["state"] == "dated")
                or (
                    day is not None
                    and (date.fromisoformat(day).isoformat() != day or not prefix)
                )
                or (prefix is not None and not re.fullmatch("[0-9a-f]{64}", prefix))
            ):
                raise ValueError("invalid date receipt")
            fixing = ident in retry
            if (
                fixing
                and (day is not None or prefix is not None)
                and prefix != specs[ident][1]
            ):
                raise ValueError("rechecked header does not match reviewed prefix")
            table = "header_rechecks" if fixing else "headers"
            with db:
                db.execute(
                    f"INSERT OR IGNORE INTO {table} VALUES(?,?,?,?)",
                    (ident, commit, day, prefix),
                )
                if db.execute(
                    f"SELECT day,prefix_sha FROM {table} WHERE id=? AND revision=?",
                    (ident, commit),
                ).fetchone() != (day, prefix):
                    raise ValueError("conflicting immutable candidate header")
            headers[ident] = (day, prefix)
            retry.discard(ident)
    by_month = {}
    sparse = {}
    deeper = {}
    depth = train_depth or {}
    excluded = {k: v for k, v in EXCLUDED.get(commit, {}).items() if k in headers}
    dated_months = {day[:7] for day, _ in headers.values() if day}
    for i, (day, _) in sorted(headers.items()):
        if i not in excluded and day and day[:7] in missing_months:
            by_month.setdefault(day[:7], []).append(i)
        elif i not in excluded and day and depth.get(day[:7], 0) > 0:
            tier = sparse if depth[day[:7]] == 1 else deeper
            tier.setdefault(day[:7], []).append(i)
    unknown_with_prefix = sum(
        day is None and prefix is not None for day, prefix in headers.values()
    )
    unknown_without_prefix = sum(prefix is None for _, prefix in headers.values())
    unknown = unknown_with_prefix + unknown_without_prefix
    return dict(
        source_commit=commit,
        total=len(urls),
        attempted=batch,
        dated=len(headers) - unknown,
        unknown=unknown,
        unknown_with_prefix=unknown_with_prefix,
        unknown_without_prefix=unknown_without_prefix,
        remaining=len(urls) - len(headers) + len(retry),
        only_excluded_months=sorted((dated_months & missing_months) - by_month.keys()),
        no_dated_candidate_months=sorted(missing_months - dated_months),
        by_missing_month=by_month,
        by_sparse_train_month=sparse,
        by_deeper_train_month=deeper,
        train_depth={m: depth[m] for m in deeper},
        excluded=excluded,
        scope="Metadata only; source frontmatter day in fixed version, not review, full text or PIT.",
    )
