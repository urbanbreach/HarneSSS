class Harness < Formula
  desc "Small native coding harness"
  homepage "https://github.com/urbanbreach/HarneSSS"
  url "https://github.com/urbanbreach/HarneSSS/releases/download/v0.1.0/harness-0.1.0-linux-x86_64-v3.tar.gz"
  sha256 "f7b6ba07950e6e329b5ebfad672112afdf5e15892d2f4ad0ed81ed7b26f37b42"
  license "MIT"
  version "0.1.0"

  depends_on :linux
  depends_on arch: :x86_64

  def install
    libexec.install Dir["*"]
    bin.write_exec_script libexec/"harness"
  end

  test do
    assert_match "harness 0.1.0", shell_output("#{bin}/harness --version")
  end
end
