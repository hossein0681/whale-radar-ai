
name: WHALE RADAR AI APK

'on':
  workflow_dispatch:

jobs:
  build:
    runs-on: ubuntu-22.04

    steps:
      - name: Checkout
        uses: actions/checkout@v4

      - name: Setup Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: Install system packages
        run: |
          sudo apt-get update
          sudo apt-get install -y git zip unzip openjdk-17-jdk \
            autoconf libtool pkg-config zlib1g-dev \
            libncurses5-dev libffi-dev libssl-dev

      - name: Prepare Android SDK
        run: |
          SDKMANAGER=$(find "$ANDROID_HOME/cmdline-tools" -name sdkmanager -type f | head -n 1)
          echo "SDKMANAGER=$SDKMANAGER"
          test -n "$SDKMANAGER"

          yes | "$SDKMANAGER" --sdk_root="$ANDROID_HOME" --licenses

          yes | "$SDKMANAGER" --sdk_root="$ANDROID_HOME" \
            "platform-tools" \
            "platforms;android-35" \
            "build-tools;35.0.0" \
            "ndk;27.3.13750724"

          mkdir -p "$ANDROID_HOME/tools/bin"
          ln -sf "$SDKMANAGER" "$ANDROID_HOME/tools/bin/sdkmanager"

          echo "ANDROID_HOME=$ANDROID_HOME" >> "$GITHUB_ENV"
          echo "ANDROID_SDK_ROOT=$ANDROID_HOME" >> "$GITHUB_ENV"

      - name: Install Buildozer
        run: |
          python -m venv buildenv
          source buildenv/bin/activate
          pip install --upgrade pip
          pip install buildozer cython==0.29.36

      - name: Check project files
        run: |
          test -f android_app/app.py
          test -f android_app/buildozer.spec

      - name: Build APK
        run: |
          source buildenv/bin/activate
          cd android_app
          buildozer android debug

      - name: Upload APK
        uses: actions/upload-artifact@v4
        with:
          name: WHALE-RADAR-AI-APK
          path: android_app/bin/*.apk
          if-no-files-found: error
