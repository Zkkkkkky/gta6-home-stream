"""Fetch pinned Moonlight v12.2 Java dependencies for the local javac/D8 build."""
import hashlib
import io
from pathlib import Path
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor

DEST = Path(__file__).resolve().parents[1] / "runtime" / "android-deps"
CACHE = DEST / "cache"
ARTIFACTS = """\
https://repo.maven.apache.org/maven2/org/lsposed/hiddenapibypass/hiddenapibypass/6.1/hiddenapibypass-6.1.aar e3161dd21c97a4540b1698a33f7062aeaa1450008e1e2176070e5380f7a6324c
https://repo.maven.apache.org/maven2/org/bouncycastle/bcprov-jdk18on/1.85.2/bcprov-jdk18on-1.85.2.jar 986b0fb92ec10e0c66b43e036ce0077e6150cfaecd1db9fb92b56672e157afe5
https://repo.maven.apache.org/maven2/org/bouncycastle/bcpkix-jdk18on/1.85/bcpkix-jdk18on-1.85.jar c9f82b2d4e99c4bbdfccf684e52cc06ea06a0b567bfd0d08f9c5a3f417055996
https://repo.maven.apache.org/maven2/org/bouncycastle/bcutil-jdk18on/1.85/bcutil-jdk18on-1.85.jar 590f55ed5d68529239898a4a5c4f730b6e37f45d1cfa3fbe51f8485abe32c42d
https://repo.maven.apache.org/maven2/org/jcodec/jcodec/0.2.5/jcodec-0.2.5.jar 890329dad124e8b739c1d6602a59a53c8a474daddff265c2561e21c498496c81
https://repo.maven.apache.org/maven2/com/squareup/okhttp3/okhttp-android/5.5.0/okhttp-android-5.5.0.aar 6c7fd12f092e64ca2eae0b8a8023900c0d7ffec57888cf8abc8085c6f42e1dcc
https://repo.maven.apache.org/maven2/org/jmdns/jmdns/3.6.3/jmdns-3.6.3.jar 6b6eb1623cb1d9e51467312ea62c567da005c2aa5a95347f566a11b8703c0ef1
https://repo.maven.apache.org/maven2/org/slf4j/slf4j-api/2.0.7/slf4j-api-2.0.7.jar 5d6298b93a1905c32cda6478808ac14c2d4a47e91535e53c41f7feeb85d946f4
https://jitpack.io/com/github/cgutman/ShieldControllerExtensions/1.0.1/ShieldControllerExtensions-1.0.1.aar f53ddeedfa584db60d66e11ba675d322813b60706f9b213976bf95994fcb7384
https://repo.maven.apache.org/maven2/com/squareup/okio/okio-jvm/3.18.1/okio-jvm-3.18.1.jar b97b640557a650d15411f2be29aef558c4e422a83653cb18ba494311dbed18be
https://dl.google.com/dl/android/maven2/androidx/annotation/annotation-jvm/1.10.0/annotation-jvm-1.10.0.jar ddd072ddbb553178e205517ce777b2f05aa9e412982d9ecb4eedc74f1212f697
https://dl.google.com/dl/android/maven2/androidx/startup/startup-runtime/1.2.0/startup-runtime-1.2.0.aar f51d361d17b30b09cfb9e2aebf301d113f99437cbf462a066092795fb60eddd2
https://repo.maven.apache.org/maven2/org/jetbrains/kotlin/kotlin-stdlib/2.1.21/kotlin-stdlib-2.1.21.jar 263bdc679e1f62012db7b091796279b6d71cf36f4797a98ff1ace05835f201c8
https://repo.maven.apache.org/maven2/org/jetbrains/annotations/13.0/annotations-13.0.jar ace2a10dc8e2d5fd34925ecac03e4988b2c0f851650c94b8cef49ba1bd111478
https://dl.google.com/dl/android/maven2/androidx/tracing/tracing/1.0.0/tracing-1.0.0.aar 07b8b6139665b884a162eccf97891ca50f7f56831233bf25168ae04f7b568612
"""


def prepare(line):
    url, expected = line.split()
    path = CACHE / url.rsplit("/", 1)[1]
    data = path.read_bytes() if path.is_file() else b""
    if hashlib.sha256(data).hexdigest() != expected:
        with urllib.request.urlopen(url, timeout=90) as source:
            data = source.read()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("Downloaded file has unexpected SHA-256: " + url)
        path.write_bytes(data)
    if path.suffix == ".aar":
        with zipfile.ZipFile(io.BytesIO(data)) as aar:
            data = aar.read("classes.jar")
            for entry in ("assets/PublicSuffixDatabase.list", "res/values/values.xml"):
                if entry in aar.namelist():
                    target = DEST / entry
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(aar.read(entry))

    # Keep all resource entries. Remove the Java 9+ overlay, module descriptors
    # and obsolete JAR signatures from the Android-only classpath.
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(buf, "w") as out:
        for info in src.infolist():
            name = info.filename
            if name.startswith("META-INF/versions/") or name == "module-info.class":
                continue
            if name.startswith("META-INF/") and name.upper().endswith((".SF", ".RSA", ".DSA", ".EC")):
                continue
            out.writestr(info, src.read(info))
    filename = DEST / (path.stem + ".jar")
    if not filename.exists() or filename.read_bytes() != buf.getvalue():
        filename.write_bytes(buf.getvalue())
    return filename.name


if __name__ == "__main__":
    CACHE.mkdir(exist_ok=True, parents=True)
    with ThreadPoolExecutor(6) as pool:
        for artifact in pool.map(prepare, ARTIFACTS.splitlines()):
            print(artifact)
