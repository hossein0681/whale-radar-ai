
[app]

title = WHALE RADAR AI PRO

package.name = whaleradarai
package.domain = org.mis

source.dir = .
source.include_exts = py,png,jpg,kv,ttf

version = 2.0

requirements = python3,kivy,requests,arabic-reshaper,python-bidi

orientation = portrait
fullscreen = 0

android.permissions = INTERNET

android.sdk_path = /usr/local/lib/android/sdk
android.ndk_path = /usr/local/lib/android/sdk/ndk/27.3.13750724

android.api = 35
android.minapi = 24
android.ndk = 27b
android.build_tools_version = 35.0.0

android.archs = arm64-v8a

android.accept_sdk_license = True
android.skip_update = True

p4a.branch = develop

[buildozer]

log_level = 2
warn_on_root = 1
