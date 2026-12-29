class Harness < Formula
  desc "Small native coding harness"
  homepage "https://github.com/urbanbreach/HarneSSS"
  url "https://github.com/urbanbreach/HarneSSS/releases/download/v0.1.0/harness-0.1.0-linux-x86_64-v3.tar.gz"
  sha256 "d6f3e7ae712b3b44dc6a0e491680c6e3458a6d84629f9b6145dc00593eabb7ff"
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
