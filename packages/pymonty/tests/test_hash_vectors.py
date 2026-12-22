"""Recorded `hashlib` expectations, replayed without touching the host `hashlib`.

Every digest here was produced once by CPython's `hashlib` and pinned as data, so the pure-Python
cores in `pymonty.rt.stdlib._hash_core` are checked against it with no host call at replay.
The inputs come from `_stream(length)`, a repeating 0..255 pattern.
"""

from __future__ import annotations

import pytest
from conftest import RunMonty
from pymonty.rt.stdlib import _hash_core

_STREAM = bytes(range(256)) * 2


def _stream(length: int) -> bytes:
    return _STREAM[:length]


#: `(algorithm, input length, hexdigest)`.
DIGESTS: list[tuple[str, int, str]] = [
    ("md5", 0, "d41d8cd98f00b204e9800998ecf8427e"),
    ("md5", 1, "93b885adfe0da089cdf634904fd59f71"),
    ("md5", 7, "9aa461e1eca4086f9230aa49c90b0c61"),
    ("md5", 55, "6912ee65fff2d9f9ce2508cddf8bcda0"),
    ("md5", 56, "51fdd1acda72405dfdfa03fcb85896d7"),
    ("md5", 63, "48a6295221902e8e0938f773a7185e72"),
    ("md5", 64, "b2d3f56bc197fd985d5965079b5e7148"),
    ("md5", 65, "8bd7053801c768420faf816fadba971c"),
    ("md5", 127, "8402b21e7bc7906493bae0dac017f1f9"),
    ("md5", 168, "0ad9386009402849e45cadf2b3d81f76"),
    ("md5", 169, "812b6bd7293cd7959985351476905c8b"),
    ("md5", 255, "11b7aaa64c413d2f0fccf893881c46a2"),
    ("md5", 256, "e2c865db4162bed963bfaa9ef6ac18f0"),
    ("md5", 511, "225a7cf8d0ee2042db3d12284cdfa02d"),
    ("md5", 512, "f5c8e3c31c044bae0e65569560b54332"),
    ("sha1", 0, "da39a3ee5e6b4b0d3255bfef95601890afd80709"),
    ("sha1", 1, "5ba93c9db0cff93f52b521d7420e43f6eda2784f"),
    ("sha1", 7, "6dc86f11b8cdbe879bf8ba3832499c2f93c729ba"),
    ("sha1", 55, "8ae2d46729cfe68ff927af5eec9c7d1b66d65ac2"),
    ("sha1", 56, "636e2ec698dac903498e648bd2f3af641d3c88cb"),
    ("sha1", 63, "6d942da0c4392b123528f2905c713a3ce28364bd"),
    ("sha1", 64, "c6138d514ffa2135bfce0ed0b8fac65669917ec7"),
    ("sha1", 65, "69bd728ad6e13cd76ff19751fde427b00e395746"),
    ("sha1", 127, "89d7312a903f65cd2b3e34a975e55dbea9033353"),
    ("sha1", 168, "9af88ed103f83fab906e5851728b4d47c31cc5cf"),
    ("sha1", 169, "c0733dd1c6ff8f9b1463c3e3ddd299cd3f81d8f0"),
    ("sha1", 255, "fa2c27c443e60a0bcd8a1eb82d20fec20759c03e"),
    ("sha1", 256, "4916d6bdb7f78e6803698cab32d1586ea457dfc8"),
    ("sha1", 511, "11bca5b61fc1f6d59078ec5354bc6d9adecc0c5d"),
    ("sha1", 512, "dbe649daba340bce7a44b809016d914839b99f10"),
    ("sha224", 0, "d14a028c2a3a2bc9476102bb288234c415a2b01f828ea62ac5b3e42f"),
    ("sha224", 1, "fff9292b4201617bdc4d3053fce02734166a683d7d858a7f5f59b073"),
    ("sha224", 7, "ddd5babb1b05d8bccd644adc393a9e2303c850da31922c4da07574f9"),
    ("sha224", 55, "8991dfba74284e04dc7581c7c3e4068ff6cb7a63733361429834bb56"),
    ("sha224", 56, "2b2cd637c16ad7290bb067ad7d8fd04e204fa43a84366afc7130f4ef"),
    ("sha224", 63, "049e8dd7eab3378ce9f823bfb569e5b270235d4b7f9623606971998f"),
    ("sha224", 64, "c37b88a3522dbf7ac30d1c68ea397ac11d4773571aed01ddab73531e"),
    ("sha224", 65, "114b5fd665736a96585c5d5837d35250aed73c725252cbf7f8b121f6"),
    ("sha224", 127, "554c9c3f7e92b80f4121e00cc147535d377eaeb4fb1fa8e25c7f81c1"),
    ("sha224", 168, "2cdc6ddd1a2dfe7daf25f37de7c47979aa8a1e02873dde60e113e009"),
    ("sha224", 169, "da6752e8e4701407d3769e2968663012ffb2b05c9fb340474df77e60"),
    ("sha224", 255, "1650eb4eda7f578f198ed7facd003f03e8228fe6e4dfc3e50b16af2e"),
    ("sha224", 256, "88702e63237824c4eb0d0fcfe41469a462493e8beb2a75bbe5981734"),
    ("sha224", 511, "4a9e0d17bc9c489c6a77f40687894b7a1fec89572988f907dec4b194"),
    ("sha224", 512, "b8060ccc82d40c576156f7ca0333e4389e410df027d2fb8f764fa603"),
    ("sha256", 0, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
    ("sha256", 1, "6e340b9cffb37a989ca544e6bb780a2c78901d3fb33738768511a30617afa01d"),
    ("sha256", 7, "57355ac3303c148f11aef7cb179456b9232cde33a818dfda2c2fcb9325749a6b"),
    ("sha256", 55, "463eb28e72f82e0a96c0a4cc53690c571281131f672aa229e0d45ae59b598b59"),
    ("sha256", 56, "da2ae4d6b36748f2a318f23e7ab1dfdf45acdc9d049bd80e59de82a60895f562"),
    ("sha256", 63, "29af2686fd53374a36b0846694cc342177e428d1647515f078784d69cdb9e488"),
    ("sha256", 64, "fdeab9acf3710362bd2658cdc9a29e8f9c757fcf9811603a8c447cd1d9151108"),
    ("sha256", 65, "4bfd2c8b6f1eec7a2afeb48b934ee4b2694182027e6d0fc075074f2fabb31781"),
    ("sha256", 127, "92ca0fa6651ee2f97b884b7246a562fa71250fedefe5ebf270d31c546bfea976"),
    ("sha256", 168, "7f7193dd3c6c273cdd66488f8aa5dbe3542a22bf0fcda7d6fb93235178c4589e"),
    ("sha256", 169, "6e944d621f9e13bc22d4ae68aaa8cb15605ed9680acd7f16e5b0f94149b634cd"),
    ("sha256", 255, "3f8591112c6bbe5c963965954e293108b7208ed2af893e500d859368c654eabe"),
    ("sha256", 256, "40aff2e9d2d8922e47afd4648e6967497158785fbd1da870e7110266bf944880"),
    ("sha256", 511, "8a6b2159bcb392e9050f093d7cea1010993973eb3164d0099d2961c3610fb4d7"),
    ("sha256", 512, "110009dcee21620b166f3abfecb5eff7a873be729d1c2d53822e7acc5f34eb9b"),
    (
        "sha384",
        0,
        "38b060a751ac96384cd9327eb1b1e36a21fdb71114be07434c0cc7bf63f6e1da274edebfe76f65fbd51ad2f14898b95b",
    ),
    (
        "sha384",
        1,
        "bec021b4f368e3069134e012c2b4307083d3a9bdd206e24e5f0d86e13d6636655933ec2b413465966817a9c208a11717",
    ),
    (
        "sha384",
        7,
        "e6ce1896c9783a70ac4c90276cc37b37687d7e30c753975762f961ae37118d9a610242716e8359efc4975aa98c632dcf",
    ),
    (
        "sha384",
        55,
        "dcedb6b590edb4efa849c801e6b6490657a5c1e64f69269f5f63c9267f6223de24cea7aaa6b267d9bcecc15147b6c875",
    ),
    (
        "sha384",
        56,
        "7b9132d597b8873ad55bbc30f18ed3f2c9f340e7de69fb5774056c71a06d9bc2b14137e9e1c68b6b645fed28b188249d",
    ),
    (
        "sha384",
        63,
        "dd66b519f51a925814407a449c60b34c553d7652d41783ee903a810a4c9f833b8181c91c7f12283eacd6a5f8a2639ddf",
    ),
    (
        "sha384",
        64,
        "9f2c9eb7116b3d7a4ba84a74a4d4eff8a5efcf54b6d7b662693c38577914c73a214766f0a175339bb0895a863824fc0a",
    ),
    (
        "sha384",
        65,
        "14b0a9ffce149426bf5045ffc24c057451d2473186deb4f150117b855911a7641651fb1e15df406eb373d71151c46f25",
    ),
    (
        "sha384",
        127,
        "d5fcfe2fcf6b3ef375ede37c8123d9b78065fecc1d55197e2f7721e6e9a93d0ba4d7fd15f9b96dea2744df24141ba2ef",
    ),
    (
        "sha384",
        168,
        "b40764d8f066c897c3a8fe54bf21da294c6b3f1b35255f68c8ab325ab3b94ee8ae2e5173936c17fdc95c9b7c3d3d3a58",
    ),
    (
        "sha384",
        169,
        "ee7e424c550f79ba82043245c3b7d0ac32a41b876988c322b9997d87f0a0a1fb8263726b953b43b4616285a239994936",
    ),
    (
        "sha384",
        255,
        "98d7ac796c4cfb5d98a1c323656a4be8afaaad168e5ee72b6b7a3fa3260461a043e27243120d41584b58f1ae4463121a",
    ),
    (
        "sha384",
        256,
        "ffdaebff65ed05cf400f0221c4ccfb4b2104fb6a51f87e40be6c4309386bfdec2892e9179b34632331a59592737db5c5",
    ),
    (
        "sha384",
        511,
        "7263a7745daacbecd55d2c7ac6a8f4a809bc55f96e0ca54b0e8cd391e8b2992d848d49444e52ae6ee43dc135fad249c6",
    ),
    (
        "sha384",
        512,
        "4582fc82430e526886a1853411e60645fef7e8ea0c8546b7c9ba0c8416d9a98fb52ebd0c605fbb70749c4e3e5da3dbac",
    ),
    (
        "sha512",
        0,
        "cf83e1357eefb8bdf1542850d66d8007d620e4050b5715dc83f4a921d36ce9ce47d0d13c5d85f2b0ff8318d2877eec2f63b931bd47417a81a538327af927da3e",
    ),
    (
        "sha512",
        1,
        "b8244d028981d693af7b456af8efa4cad63d282e19ff14942c246e50d9351d22704a802a71c3580b6370de4ceb293c324a8423342557d4e5c38438f0e36910ee",
    ),
    (
        "sha512",
        7,
        "b7c0b47f42f7202bf7d28d6834bee365fc01ce3f0c8c8df24b4d940406c2e9c230ba88854e946ebcd786c18c748969fdf012362b7c96400604b6058950feaad4",
    ),
    (
        "sha512",
        55,
        "6856647f269c2ee3d8128f0b25427659d880641ef343300dd3cd4679168f58d6527fda70b4ebc854e2065e172b7d58c1536992c0810599259ba84a2b40c65414",
    ),
    (
        "sha512",
        56,
        "8b12b2f6fe400a51d29656e2b8c42a1bbfe6fcf3e425da430db05d1a2dda14790dee20fa8b22d8762afffe4988a5c98a4430d22a17e41e23d90fa61ab75671a9",
    ),
    (
        "sha512",
        63,
        "9dc9c5598e55dc42955695320839788e353f1d7f6ba74df74c80a8a52f463c0697f57f68835d1418f4ce9b6530cd79bd0f4c6f7e13c93feb1218c0b65c2c0561",
    ),
    (
        "sha512",
        64,
        "ee4320ebaf3fdb4f2c832b137200c08e235e0fa7bbd0eb1740c7063ba8a0d151da77e003398e1714a955d475b05e3e950b639503b452ec185de4229bc4873949",
    ),
    (
        "sha512",
        65,
        "02856cef735f9acec6b9e33f0fbc8f9804d2aa54187f382b8ae842e5d3696c07459aad2a5aed25ea5e117eb1c7ba35da6a7a8adce9e6afe3ad79e9fa42d5bba8",
    ),
    (
        "sha512",
        127,
        "eab89674feaa34e27aebeeff3c0a4d70070bb872d5e9f186cf1dbbdee517b6e35724d629ff025a5b07185e911ada7e3c8acf830aa0e4f71777bd2d44f504f7f0",
    ),
    (
        "sha512",
        168,
        "1ee6ca0866f227b27678326feda4cbf59934ab0ea2e874e9ea233aa5c67141a05c1b4c950044bb6c9b9d146520c2e3779ae44187be0dc1cc41fa7f72500b249e",
    ),
    (
        "sha512",
        169,
        "da1032057a25da7ef987a2d7cf28b927d3dbd956979679f5a6bf4ea20fe1080bd8af2dc8b1c7e236e7601bd82cfd64dfca7d03a03087475add57eadffec2ca85",
    ),
    (
        "sha512",
        255,
        "15025c9d135861ff5a549df0bfd6c398fd126613496d4e97627651e68b7b1f80407f187d7978464f0f78bfeea787600faaebbe991eddb60671cd0ce874f0a744",
    ),
    (
        "sha512",
        256,
        "1e7b80bc8edc552c8feeb2780e111477e5bc70465fac1a77b29b35980c3f0ce4a036a6c9462036824bd56801e62af7e9feba5c22ed8a5af877bf7de117dcac6d",
    ),
    (
        "sha512",
        511,
        "a496013faccd4c2cc09c214736811521533c2feb200ccbc241728f3af2831b14c1b44b7ff6eabefb62cbed6528a609e9248e9eef9949474c5888d1f8ca6262de",
    ),
    (
        "sha512",
        512,
        "edb9bed721aa6a5f6fbc6619d3a3c2be3d043043f05a9aebc7b1197a2aa9c49a57d5ddd4674c1785785088d9f1ff42c797a02adc9b817a139a50970da6c99524",
    ),
    ("sha3_224", 0, "6b4e03423667dbb73b6e15454f0eb1abd4597f9a1b078e3f5b5a6bc7"),
    ("sha3_224", 1, "bdd5167212d2dc69665f5a8875ab87f23d5ce7849132f56371a19096"),
    ("sha3_224", 7, "45c40e1c9601ffb8e7d024968e48581ce067ea33b0efcf25f85e627a"),
    ("sha3_224", 55, "10681e293cce004e088be7c67426f50d6aacc7e31447b0f73a425c35"),
    ("sha3_224", 56, "fc95d44e806cbbd484e379882238f555fda923878c443abe4ce4cdd6"),
    ("sha3_224", 63, "05e05c93d7f8b002eb5fab6958a32d124e000143b63835ddf64e48fa"),
    ("sha3_224", 64, "fe7c26ee7d8a00d407efc65dcd88809f25f8e37395148733e6efc3b5"),
    ("sha3_224", 65, "c5c12a29147a04da59ce54cc657a26ad2b7e65e679f64684915be492"),
    ("sha3_224", 127, "e0ab99e85cc24d5aa35b2b2d5a80f15cc70fe6443fa8ed433f9dd8e2"),
    ("sha3_224", 168, "58e2d8551f4cb53e9ce8cdfba50a81fd14e0b112a42007b03737372c"),
    ("sha3_224", 169, "44c06523fcd275b5cefce7d0fad88ed27f984ef8baa6c58e6bbfae73"),
    ("sha3_224", 255, "d95c168e8f666375a1c7d574686d36293fcfd3717d79b212d47d97b7"),
    ("sha3_224", 256, "bd34c1faa03a01db5e0c3a3d5e0440d6e5e361060f3dc9d149a26812"),
    ("sha3_224", 511, "90d10046596e9a14e2ba9f6455c9a76b1d078303c244e43f5b3c6c3e"),
    ("sha3_224", 512, "fe51c5d76248e1e9d301296ae8ab9469d28634b4ad3e9e78c8b09d47"),
    ("sha3_256", 0, "a7ffc6f8bf1ed76651c14756a061d662f580ff4de43b49fa82d80a4b80f8434a"),
    ("sha3_256", 1, "5d53469f20fef4f8eab52b88044ede69c77a6a68a60728609fc4a65ff531e7d0"),
    ("sha3_256", 7, "59b1add388b7d625d2797894a4d88c7554a796a5a3d8ae232bf5f86bd72d5756"),
    ("sha3_256", 55, "a91a138e3374d2d8fa4791b83a93a311a06a2926ef70153428cf6e1b239c10d4"),
    ("sha3_256", 56, "d192f5964dc70118fcac64bf0eb838009b816d344f67b04e8e78d5bde783e54a"),
    ("sha3_256", 63, "ba7af58d214bb604bcaad40ad55cca7d9815e7535f1c9837be8fb8fee2519560"),
    ("sha3_256", 64, "c8ad478f4e1dd9d47dfc3b985708d92db1f8db48fe9cddd459e63c321f490402"),
    ("sha3_256", 65, "9a11f135d2231be8ee824d1e9d3204018870defc2f469f34ef5969b4815cec3c"),
    ("sha3_256", 127, "c66018e60c774d770cc6539d42c023fa974c29e3fe2db5925f226b9cc5cf8b05"),
    ("sha3_256", 168, "369a33badfa618d58d16aaddeaff98d66b30a70c2deee42fc809b9721dc1c524"),
    ("sha3_256", 169, "6d9ef22b871f8518d91fe5fd48baf514f1165eca0a145f8975eb4b40898dab7c"),
    ("sha3_256", 255, "ceb94e2e8bd45bbb4af2a3aaa05cc3f7bc010a6c68e242923ce3731a108df8e1"),
    ("sha3_256", 256, "9b04c091da96b997afb8f2585d608aebe9c4a904f7d52c8f28c7e4d2dd9fba5f"),
    ("sha3_256", 511, "1c104a1829e7692c0dfa9bd445b79a5919cc11577f8ae90eabed3aa0816871a3"),
    ("sha3_256", 512, "d4728ea5e9f3819f2b4760151a8f802dbe9f941fd6fb59b3715892436555772a"),
    (
        "sha3_384",
        0,
        "0c63a75b845e4f7d01107d852e4c2485c51a50aaaa94fc61995e71bbee983a2ac3713831264adb47fb6bd1e058d5f004",
    ),
    (
        "sha3_384",
        1,
        "127677f8b66725bbcb7c3eae9698351ca41e0eb6d66c784bd28dcdb3b5fb12d0c8e840342db03ad1ae180b92e3504933",
    ),
    (
        "sha3_384",
        7,
        "4ca74fca7427ee6b1761eed920ceda439c78daefc6bbba71a0689f0f4427e5c4fdcaaa52b4914cac70be64954a6cf684",
    ),
    (
        "sha3_384",
        55,
        "a9fb298676f605c92c722fb6ab428a0e8739d019eb7c11728627128c7c94b66ed5d85fc95852cc4cae72b809600d6b27",
    ),
    (
        "sha3_384",
        56,
        "d21e03c7c28b25e16e92c070361fe0a66d7038fefb67f1684da7cd498325f837018c92ec8009ed6cf75b94fdc758ee2e",
    ),
    (
        "sha3_384",
        63,
        "327f97ee34ea7ddce677a4f7cf3531fc5d47f57394a0e62b8e86dd5fd0690286ee28e6235e8fd296070ef2813c816aed",
    ),
    (
        "sha3_384",
        64,
        "adf2ec9d4c135c64ddd796af90462ff4ec1d3542cc7002dd8cfc20fac50a0fae01a65d35b000d191398a5ec57a1954e4",
    ),
    (
        "sha3_384",
        65,
        "75d6ea64d59ec622bda970ed8bf034ef19840e1797426651198982fbd8899f6907ca3a5910e2cb44aa48adc149d07b43",
    ),
    (
        "sha3_384",
        127,
        "ec728f56eaefc03913fd2540aa1ea2d10bc4631a074a793aa8db687e9c3fe8b6581c37445aa6c2c90bf76a489b62d2c2",
    ),
    (
        "sha3_384",
        168,
        "a4f7bac5adf27c96bfcb084091d93c51b4e6e8442a7a1d473171c2d5a73f97ea8fbc4d619fcaa642d3b3aa97c9d7cbc6",
    ),
    (
        "sha3_384",
        169,
        "6858babfdd40fb2890e6efd2d32a06c5c9579c1ed70aca8796bd1b512e61233b0a3114cf78ef02cd9b2407c9d26447fa",
    ),
    (
        "sha3_384",
        255,
        "f5cc4de5026a9359382b096635ea02874262dc3e657fd8eb10e297df8a77326ef8f73220f4564ab23c092f24e68fda76",
    ),
    (
        "sha3_384",
        256,
        "e834031d7bab82ac00905187335595e020c5bd3220924f4f551d7485931d2cb9efe90b6574fc46b63265314781de017a",
    ),
    (
        "sha3_384",
        511,
        "0d45971516de4f83cc9ea3b5d9279977908bc620b8c4eb5785a08e5f1046e63be748d8601483ba07a04720c1ecd0fda2",
    ),
    (
        "sha3_384",
        512,
        "d53b516853f5acb4aafda59d6f740f6999c9e5211c51039c6d645bf983d7ba0bdf1231b55090b55e3599ee7aaa62d3bf",
    ),
    (
        "sha3_512",
        0,
        "a69f73cca23a9ac5c8b567dc185a756e97c982164fe25859e0d1dcc1475c80a615b2123af1f5f94c11e3e9402c3ac558f500199d95b6d3e301758586281dcd26",
    ),
    (
        "sha3_512",
        1,
        "7127aab211f82a18d06cf7578ff49d5089017944139aa60d8bee057811a15fb55a53887600a3eceba004de51105139f32506fe5b53e1913bfa6b32e716fe97da",
    ),
    (
        "sha3_512",
        7,
        "598d98add2fc26b551e9e7385551f760898230a51f0e507c567fd502317a521e8ffdcc062302286c975811478b89046cde9d148814bb4efc21b5c901eff0e151",
    ),
    (
        "sha3_512",
        55,
        "355541fa3eecd27b1dca8d596b3c41f0c60d85034f8811e2d15fa8977e25433f297c5c14775a0e5c26429062b952be7dc2dab84a69a56ffab826cdcb49aab4ab",
    ),
    (
        "sha3_512",
        56,
        "2cb606cd80f35fcb14183916dd04c4508eb0ac03cc24cf0da485248758bf0910084ce6c503acfc76962564c13d9eeec408c3cea22eeff9c7d41b206ed8f74f10",
    ),
    (
        "sha3_512",
        63,
        "6a930b07a37e9f0c62e2a220ffce9dea8d8e34ba52c0a7311c5f4090a253f16c9281bc0de528e5ef86f187c3185f2ed244352a5ddf5fc09e99b4008feafc584c",
    ),
    (
        "sha3_512",
        64,
        "cb29601efbee71f4dfbb7f1c2bdaeafdb212df6ae35f8bb1ee6c0a245b99f3f35a82957567a30cfb01ae28b94c7223a62c5c786e8624b8faddcb913e3ab2ce71",
    ),
    (
        "sha3_512",
        65,
        "c4d102c41b4f588324e3c9e880addf370874b30fb6c814ece42b599eb8c1563d88e89225e7bb5cf4dc8caec9e7b729664d421e5ad72b94552d57fd04b254d551",
    ),
    (
        "sha3_512",
        127,
        "73bb20ba4987e427db00b5d42e431b3a37232f41ca4d29591758f26e73788a3b3468eacc9415f4bce5ba6aecda14750080ede3f0d1017727359d215a770f76d0",
    ),
    (
        "sha3_512",
        168,
        "9567f47a24e5c3b934777516554d4875de4b1d8a59e18b6983827dd9bf394414eefdccf8f6b10acd3c08afa951be34a31d11065ccd486e71b530f33b7ef263e0",
    ),
    (
        "sha3_512",
        169,
        "90334a76f71e06e0be572822109e7595f5ebcedbc668a863e50667aa79f372ec108f2ecf760e9439f2f212fa2bda28dbe4f1c69750d7ddcae9df2cd8aa813cd9",
    ),
    (
        "sha3_512",
        255,
        "800d31cec315a30cf647df7736bc2a57df5b82cae0fce83edfed4b5f3c34a44dfebe79d35d89439d8208d26b69a0a9d050f7d3966a03d77a7b1111772dbb9b69",
    ),
    (
        "sha3_512",
        256,
        "3a843af1f872928f0bbbb513207a1a8e14e3d911269fff521292d07dbd5e2e520d6c2634292801184ffa54fd5f1e992ccfdaff8162f5c5f6d1ea79dbcae97e1d",
    ),
    (
        "sha3_512",
        511,
        "1952b9d2b44fdea337ed7a361546ae24cccd24ab182f77982b4168d1f8d2cb58a5adc2324380c4917912aead2ce706dbe1127ffe9dacb2729b842ee9995b4c85",
    ),
    (
        "sha3_512",
        512,
        "584cc702c2229a0abc789bfa64b4271fb8f0bb78671588b9ef1d093ea3d472584c6d43b5683359472f441b33856f682859f0c3954b56808fd1fba0b59c9d1954",
    ),
    (
        "blake2b",
        0,
        "786a02f742015903c6c6fd852552d272912f4740e15847618a86e217f71f5419d25e1031afee585313896444934eb04b903a685b1448b755d56f701afe9be2ce",
    ),
    (
        "blake2b",
        1,
        "2fa3f686df876995167e7c2e5d74c4c7b6e48f8068fe0e44208344d480f7904c36963e44115fe3eb2a3ac8694c28bcb4f5a0f3276f2e79487d8219057a506e4b",
    ),
    (
        "blake2b",
        7,
        "8f945ba700f2530e5c2a7df7d5dce0f83f9efc78c073fe71ae1f88204a4fd1cf70a073f5d1f942ed623aa16e90a871246c90c45b621b3401a5ddbd9df6264165",
    ),
    (
        "blake2b",
        55,
        "659858f0b5c9edab5b94fd732f6e6b17c51cc096104f09beb3afc3aa467c2ecf885c4c6541effa9023d3b5738ae5a14d867e15db06fe1f9d1127b77e1aabb516",
    ),
    (
        "blake2b",
        56,
        "26cca0126f5d1a813c62e5c71001c046f9c92095704550be5873a495a999ad010a4f79491f24f286500adce1a137bc2084e4949f5b7294cefe51ecaff8e95cba",
    ),
    (
        "blake2b",
        63,
        "d10bf9a15b1c9fc8d41f89bb140bf0be08d2f3666176d13baac4d381358ad074c9d4748c300520eb026daeaea7c5b158892fde4e8ec17dc998dcd507df26eb63",
    ),
    (
        "blake2b",
        64,
        "2fc6e69fa26a89a5ed269092cb9b2a449a4409a7a44011eecad13d7c4b0456602d402fa5844f1a7a758136ce3d5d8d0e8b86921ffff4f692dd95bdc8e5ff0052",
    ),
    (
        "blake2b",
        65,
        "fcbe8be7dcb49a32dbdf239459e26308b84dff1ea480df8d104eeff34b46fae98627b450c2267d48c0946a697c5b59531452ac0484f1c84e3a33d0c339bb2e28",
    ),
    (
        "blake2b",
        127,
        "b6292669ccd38d5f01caae96ba272c76a879a45743afa0725d83b9ebb26665b731f1848c52f11972b6644f554c064fa90780dbbbf3a89d4fc31f67df3e5857ef",
    ),
    (
        "blake2b",
        168,
        "5ce1042ab4d542c2f9ee9d17262af8164098935bef173d0e18489b04841746cd2f2df866bd7da6e5ef9024c648023ec723ab9c62fd80285739d84f15d2ab515a",
    ),
    (
        "blake2b",
        169,
        "8488396bd4a8729b7a473178f232dadf3f0f8e22678ba5a43e041e72da1e2cf82194c307207a54cb8156293339eaec693ff66bfcd5efc65e95e4ecaf54530abd",
    ),
    (
        "blake2b",
        255,
        "5b21c5fd8868367612474fa2e70e9cfa2201ffeee8fafab5797ad58fefa17c9b5b107da4a3db6320baaf2c8617d5a51df914ae88da3867c2d41f0cc14fa67928",
    ),
    (
        "blake2b",
        256,
        "1ecc896f34d3f9cac484c73f75f6a5fb58ee6784be41b35f46067b9c65c63a6794d3d744112c653f73dd7deb6666204c5a9bfa5b46081fc10fdbe7884fa5cbf8",
    ),
    (
        "blake2b",
        511,
        "13168377cc369541f6819b436d22a260d3e824ec54a1ae69d97b57072715e54f1c4962bb2780110b18fbb258eb4a47381a709e6091817d1556f856e6fac2a9b4",
    ),
    (
        "blake2b",
        512,
        "c59ab1095ca4579525338b6b74689ff234bc3fe9765fe26dfb04ddceaee0ab84dfd8967594cb261fcd88687f4454d80f718116c1b3c32f9f7e169357468cbe67",
    ),
    ("blake2s", 0, "69217a3079908094e11121d042354a7c1f55b6482ca1a51e1b250dfd1ed0eef9"),
    ("blake2s", 1, "e34d74dbaf4ff4c6abd871cc220451d2ea2648846c7757fbaac82fe51ad64bea"),
    ("blake2s", 7, "598001fafbe8f94ec66dc827d012cfcbba2228569f448e89ea2208c8bf769293"),
    ("blake2s", 55, "f4495470f226c8c214be08fdfad4bc4a2a9dbea9136a210df0d4b64929e6fc14"),
    ("blake2s", 56, "e290dd270b467f34ab1c002d340fa016257ff19e5833fdbbf2cb401c3b2817de"),
    ("blake2s", 63, "e57cb79487dd57902432b250733813bd96a84efce59f650fac26e6696aefafc3"),
    ("blake2s", 64, "56f34e8b96557e90c1f24b52d0c89d51086acf1b00f634cf1dde9233b8eaaa3e"),
    ("blake2s", 65, "1b53ee94aaf34e4b159d48de352c7f0661d0a40edff95a0b1639b4090e974472"),
    ("blake2s", 127, "f18417b39d617ab1c18fdf91ebd0fc6d5516bb34cf39364037bce81fa04cecb1"),
    ("blake2s", 168, "715c99c7d57580cf9753b4c1d795e45a83fbb228c0d36fbe20faf39bdd6d4e85"),
    ("blake2s", 169, "e457d6ad1e67cb9bbd17cbd698fa6d7dae0c9b7ad6cbd6539634e32a719c8492"),
    ("blake2s", 255, "f03f5789d3336b80d002d59fdf918bdb775b00956ed5528e86aa994acb38fe2d"),
    ("blake2s", 256, "5fdeb59f681d975f52c8e69c5502e02a12a3afcc5836ba58f42784c439228781"),
    ("blake2s", 511, "a1d67024ce9d19b1918db53732a801fc46b969c47f2daa3ac9dbe55618629749"),
    ("blake2s", 512, "aeb5499d81f14cb10c2539411cbe3e71167293458543bfa4ca1f9584625fd4c6"),
]

#: `(algorithm, input length, hexdigest)` for the extendable-output SHAKEs.
SHAKE_DIGESTS: list[tuple[str, int, str]] = [
    ("shake_128", 0, ""),
    ("shake_128", 1, "58"),
    ("shake_128", 16, "5881092dd818bf5cf8a3ddb793fbcba7"),
    ("shake_128", 32, "5881092dd818bf5cf8a3ddb793fbcba74097d5c526a6d35f97b83351940f2cc8"),
    (
        "shake_128",
        64,
        "5881092dd818bf5cf8a3ddb793fbcba74097d5c526a6d35f97b83351940f2cc844c50af32acd3f2cdd066568706f509bc1bdde58295dae3f891a9a0fca578378",
    ),
    (
        "shake_128",
        168,
        "5881092dd818bf5cf8a3ddb793fbcba74097d5c526a6d35f97b83351940f2cc844c50af32acd3f2cdd066568706f509bc1bdde58295dae3f891a9a0fca5783789a41f8611214ce612394df286a62d1a2252aa94db9c538956c717dc2bed4f232a0294c857c730aa16067ac1062f1201fb0d377cfb9cde4c63599b27f3462bba4a0ed296c801f9ff7f57302bb3076ee145f97a32ae68e76ab66c48d51675bd49acc29082f5647584e",
    ),
    (
        "shake_128",
        200,
        "5881092dd818bf5cf8a3ddb793fbcba74097d5c526a6d35f97b83351940f2cc844c50af32acd3f2cdd066568706f509bc1bdde58295dae3f891a9a0fca5783789a41f8611214ce612394df286a62d1a2252aa94db9c538956c717dc2bed4f232a0294c857c730aa16067ac1062f1201fb0d377cfb9cde4c63599b27f3462bba4a0ed296c801f9ff7f57302bb3076ee145f97a32ae68e76ab66c48d51675bd49acc29082f5647584e6aa01b3f5af057805f973ff8ecb8b226ac32ada6f01c1fcd4818cb006aa5b4cd",
    ),
    ("shake_256", 0, ""),
    ("shake_256", 1, "48"),
    ("shake_256", 16, "483366601360a8771c6863080cc4114d"),
    ("shake_256", 32, "483366601360a8771c6863080cc4114d8db44530f8f1e1ee4f94ea37e78b5739"),
    (
        "shake_256",
        64,
        "483366601360a8771c6863080cc4114d8db44530f8f1e1ee4f94ea37e78b5739d5a15bef186a5386c75744c0527e1faa9f8726e462a12a4feb06bd8801e751e4",
    ),
    (
        "shake_256",
        168,
        "483366601360a8771c6863080cc4114d8db44530f8f1e1ee4f94ea37e78b5739d5a15bef186a5386c75744c0527e1faa9f8726e462a12a4feb06bd8801e751e41385141204f329979fd3047a13c5657724ada64d2470157b3cdc288620944d78dbcddbd912993f0913f164fb2ce95131a2d09a3e6d51cbfc622720d7a75c6334e8a2d7ec71a7cc29cf0ea610eeff1a588290a53000faa79932becec0bd3cd0b33a7e5d397fed1ada",
    ),
    (
        "shake_256",
        200,
        "483366601360a8771c6863080cc4114d8db44530f8f1e1ee4f94ea37e78b5739d5a15bef186a5386c75744c0527e1faa9f8726e462a12a4feb06bd8801e751e41385141204f329979fd3047a13c5657724ada64d2470157b3cdc288620944d78dbcddbd912993f0913f164fb2ce95131a2d09a3e6d51cbfc622720d7a75c6334e8a2d7ec71a7cc29cf0ea610eeff1a588290a53000faa79932becec0bd3cd0b33a7e5d397fed1ada9442b99903f4dcfd8559ed3950faf40fe6f3b5d710ed3b677513771af6bfe119",
    ),
]

#: `(algorithm, password, salt, iterations, dklen, key)`.
PBKDF2: list[tuple[str, bytes, bytes, int, int, str]] = [
    (
        "sha256",
        b"pw",
        b"salt",
        1,
        32,
        "6f4ad8c78ec365c060e648eb694ee40dea58484b0371fbd61715ac4410b7380a",
    ),
    (
        "sha256",
        b"pw",
        b"salt",
        2,
        32,
        "061df616343cb988307172e2c3074be63e953b28237ea96184f6a48bec7a8a55",
    ),
    (
        "sha256",
        b"pw",
        b"salt",
        1000,
        32,
        "0a38253555ce37f5c72a6b703f996814ebf241f203af146e93dcdeb031c5567e",
    ),
    ("sha256", b"pw", b"salt", 1000, 16, "0a38253555ce37f5c72a6b703f996814"),
    ("md5", b"pw", b"salt", 2, 16, "4be3d687bfd2830f9cc9cab3c7e5dad2"),
    ("sha1", b"pw", b"salt", 2, 20, "133a0b823b029801576d5a38793387e88064dd5f"),
    (
        "sha224",
        b"pw",
        b"salt",
        3,
        40,
        "26ada39be31f195500c2ef7890d39b8a230230af9d54791eac49e368259d681bbef6a6b4b27e41ca",
    ),
    (
        "sha384",
        b"pw",
        b"salt",
        3,
        40,
        "b9a2cf5af8187f5db8f65515496af1cad62f721fe138e5d1f2d33c18ef0d7daaeb4c87a604005452",
    ),
    (
        "sha512",
        b"pwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpw",
        b"salt",
        3,
        100,
        "a079e5d89560f76f030ad7362265da74343cf70efed407534085b8dc409a0ff276ad6f572083dabacb59c246462c20643af553913f25780390388dea19ac2d2417113c46f4e4553628402f4ccfd1a33a1f9260c6da9c2dc972d730443ea5a591d8711b2f",
    ),
    (
        "sha3_256",
        b"pw",
        b"salt",
        2,
        32,
        "7707a0647b20a494f286cd484e35b19e86abd7b79c3dfb23592460ee3ea8512d",
    ),
    (
        "sha3_512",
        b"pwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpwpw",
        b"salt",
        3,
        40,
        "f0b6b44b3c8a05267307fe0f47d17680ea2c4d776caae33a79c8d1fa49c8864a16d118cf58fc9127",
    ),
    (
        "blake2s",
        b"pw",
        b"salt",
        3,
        40,
        "e58fc154da8b4ed854821c83557c3b2b2135b8246c3f79ea2db33021b99953095f35a46f2fb2609e",
    ),
    (
        "blake2b",
        b"pw",
        b"salt",
        3,
        64,
        "b8af03a148b71b1d13a52b37123c76c916b09f084879c57353999b4f9954b9efc1e92fd9b8f4f02af58bfaaf1674d136064b605f878c79d04fc26f06dc518b93",
    ),
    (
        "sha256",
        b"",
        b"",
        1,
        32,
        "f7ce0b653d2d72a4108cf5abe912ffdd777616dbbb27a70e8204f3ae2d0f6fad",
    ),
    (
        "sha256",
        b"pppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppppp",
        b"s",
        4,
        100,
        "be6be86c12ead6c5f4e7872f5495f3c09c255afe51308460ec052e9cc118b494eb9e68f9fa1b777f4cc66a17b8b39e1da6b0f6119ce7923a3834d5336f03e4eb91dfba59c0662ac9a49ae4bb814dfd627f388cfd8ddd574023cc746c36f96b074c835d7a",
    ),
]

#: `(keyword parameters, input, hexdigest)`.
BLAKE2B: list[tuple[dict[str, object], bytes, str]] = [
    ({"digest_size": 16}, b"abc", "cf4ab791c62b8d2b2109c90275287816"),
    ({"digest_size": 1}, b"abc", "6b"),
    (
        {"key": b"k"},
        b"abc",
        "aa65cf292e7df1f7439b350072d55485083ccf55b149a400c8c0548233f46447d9f95242a31bf783081c997a6c26e086bc8c0f363dd0c03e8f8edfae0c4aa5ca",
    ),
    (
        {"key": b"k", "salt": b"s", "person": b"p"},
        b"abc",
        "e84dbf3bcc0834d7de3820e9d6fe51d90805be8ffd9502b9d3b00fa5250b715c7bc891befc79967a50ca512ea11c7b91dc2b8bb1a1e22b4556587039de9ba31a",
    ),
    (
        {"fanout": 0},
        b"",
        "af166f0b4775581fdf0ebf9cb02810b8706b98f9cc676d892f7be424c39ad8b59f2b9486bc69000ecb7c77c71360aa923b48f2c6f8937a90324768973110c1fc",
    ),
    (
        {"last_node": True},
        b"",
        "05cc8cc53183c6fb48571cf02ad1984d562bdff1ef31e3db83725fe4a71b276a3e1206e2904286ceb87f292bca618fff58ee2cb65399d3e197dff83a45602d99",
    ),
    (
        {"depth": 2},
        b"",
        "e53fa85be194c204263a01054c891013b7ae7600bc346f47b2000b0a57368896e9e7b1ee02406688256c74ce4f2f68c5d181a25f0dc3bf36a4e05a9e98466449",
    ),
    (
        {},
        b"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
        "fe42f4108dd98f9b4f19fb21f386dfbe9a860256176e0312a1f0de66a3aed2a5ed361a16f6128fe27b6c88d8f39eeaddca46f1c2c9357965f893d0a7d64bd1cb",
    ),
]

BLAKE2S: list[tuple[dict[str, object], bytes, str]] = [
    ({"digest_size": 16}, b"abc", "aa4938119b1dc7b87cbad0ffd200d0ae"),
    ({"digest_size": 1}, b"abc", "0d"),
    ({"key": b"k"}, b"abc", "b34bf0a0fd9106b51f4067e3b0e35e4dd53de2073d06d55e2db96786a2bbdc79"),
    (
        {"key": b"k", "salt": b"s", "person": b"p"},
        b"abc",
        "9b5fa9351929130a41d4620577ae8ad75605457fd3889ad038e124fbeae80ee2",
    ),
    ({"fanout": 0}, b"", "0d3c450833c6c28bfd54729394de1935e2b99e92fc829c99153515c563abb952"),
    ({"last_node": True}, b"", "24fc113c3dbe8c84493c7040aeaf0d68cc3b7bab0dcdae49dbbb4a70259d5c36"),
    ({"depth": 2}, b"", "26507232699e3428a4043556b272d65b3f623221d749348f0f1ae7cd33040f48"),
    (
        {},
        b"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
        "72cf091f39bb5de7119785d2d64dcfd7bb6b95690197c817d7fbe48b9a52bf8c",
    ),
]


@pytest.mark.parametrize(("name", "length", "expected"), DIGESTS)
def test_digests_match_the_recorded_stream(name: str, length: int, expected: str) -> None:
    core = getattr(_hash_core, ALGORITHM_CLASSES[name])()
    core.update(_stream(length))
    assert core.hexdigest() == expected


@pytest.mark.parametrize(("name", "length", "expected"), SHAKE_DIGESTS)
def test_shake_digests_match_the_recorded_stream(name: str, length: int, expected: str) -> None:
    core = getattr(_hash_core, ALGORITHM_CLASSES[name])()
    core.update(b"abc")
    assert core.digest_xof(length).hex() == expected


@pytest.mark.parametrize(("name", "password", "salt", "iterations", "dklen", "expected"), PBKDF2)
def test_pbkdf2_matches_the_recorded_keys(
    name: str, password: bytes, salt: bytes, iterations: int, dklen: int, expected: str
) -> None:
    factory = getattr(_hash_core, ALGORITHM_CLASSES[name])
    assert _hash_core.pbkdf2(factory, password, salt, iterations, dklen).hex() == expected


@pytest.mark.parametrize(("parameters", "data", "expected"), BLAKE2B)
def test_blake2b_parameters_match(
    parameters: dict[str, object], data: bytes, expected: str
) -> None:
    core = _hash_core.Blake2b(**parameters)
    core.update(data)
    assert core.hexdigest() == expected


@pytest.mark.parametrize(("parameters", "data", "expected"), BLAKE2S)
def test_blake2s_parameters_match(
    parameters: dict[str, object], data: bytes, expected: str
) -> None:
    core = _hash_core.Blake2s(**parameters)
    core.update(data)
    assert core.hexdigest() == expected


ALGORITHM_CLASSES = {
    "md5": "Md5",
    "sha1": "Sha1",
    "sha224": "Sha224",
    "sha256": "Sha256",
    "sha384": "Sha384",
    "sha512": "Sha512",
    "sha3_224": "Sha3_224",
    "sha3_256": "Sha3_256",
    "sha3_384": "Sha3_384",
    "sha3_512": "Sha3_512",
    "shake_128": "Shake128",
    "shake_256": "Shake256",
    "blake2b": "Blake2b",
    "blake2s": "Blake2s",
}


def test_copy_isolation_is_core_state(monty_run: RunMonty) -> None:
    """`copy()` must fork the stream, which is what makes a sandbox dump restorable."""
    assert monty_run(
        "import hashlib\n"
        "base = hashlib.sha256(b'abc')\n"
        "clone = base.copy()\n"
        "clone.update(b'xyz')\n"
        "(base.hexdigest(), clone.hexdigest())"
    ) == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
        "f312795e322c87461a6f3c49e09897c59ca0d5a36245d2a00f08cbc66eee976d",
    )
