// SPDX-License-Identifier: LicenseRef-MITNC-1.1
// Rights-Reserved: TDM reserved under EU 2019/790 Art. 4(3), subject to LICENSE

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace AsciiVideoPlayer
{
    internal enum SourceMode
    {
        Local,
        Builtin
    }

    internal sealed class ProbeResult
    {
        public bool Ok;
        public string Kind = "";
        public string Desc = "";
        public string Error = "";
    }

    internal sealed class ResolvedTarget
    {
        public string Path = "";
        public string Label = "";
    }

    internal sealed class ExportResult
    {
        public bool Ok;
        public int Count;
        public string Error = "";
    }

    internal sealed class MainForm : Form
    {
        private const string AppTitle = "ASCII 字符视频播放器";
        private const string BuiltinName = "bad_apple.mp4";

        private readonly string _exeDir;
        private readonly string _backendPath;
        private readonly string _builtinPath;

        private Label _lblTitle;
        private Label _lblSubtitle;
        private GroupBox _grpSource;
        private GroupBox _grpOptions;
        private GroupBox _grpStatus;
        private RadioButton _rbLocal;
        private RadioButton _rbBuiltin;
        private TextBox _txtPath;
        private Button _btnBrowse;
        private Button _btnClear;
        private Button _btnBadApple;
        private Label _lblColor;
        private Label _lblRamp;
        private ComboBox _cbColor;
        private ComboBox _cbRamp;
        private CheckBox _chkFull;
        private CheckBox _chkAudio;
        private Label _lblCurrent;
        private TextBox _txtStatus;
        private Button _btnPlay;
        private Button _btnExport;
        private Button _btnStop;
        private Button _btnExit;

        private readonly Dictionary<string, ProbeResult> _probeResults = new Dictionary<string, ProbeResult>();
        private readonly Dictionary<string, Task<ProbeResult>> _probeTasks = new Dictionary<string, Task<ProbeResult>>();
        private readonly SemaphoreSlim _probeGate = new SemaphoreSlim(1, 1);

        private Process _playProc;
        private string _playLabel = "";
        private bool _stopRequested;
        private bool _launching;
        private bool _exporting;
        private bool _suppressSourceEvents;
        private SourceMode _source = SourceMode.Local;

        public MainForm()
        {
            _exeDir = AppContext.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            _backendPath = Path.Combine(_exeDir, "ascii_backend.exe");
            _builtinPath = Path.Combine(_exeDir, "resources", BuiltinName);

            BuildUi();
            Load += async (sender, e) => await PrefetchBuiltinAsync();
        }

        // ------------------------------------------------------------------
        // 界面构建（与原 tkinter 布局、文字、顺序一致）
        // ------------------------------------------------------------------
        private void BuildUi()
        {
            Text = AppTitle;
            Font = new Font("Microsoft YaHei UI", 9F);
            AutoScaleMode = AutoScaleMode.Dpi;
            AutoScaleDimensions = new SizeF(96F, 96F);
            ClientSize = new Size(640, 492);
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            MinimizeBox = true;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = SystemColors.Control;

            _lblTitle = new Label
            {
                Text = "ASCII 字符视频播放器",
                Font = new Font("Microsoft YaHei UI", 11F, FontStyle.Bold),
                AutoSize = true,
                Location = new Point(12, 10)
            };
            Controls.Add(_lblTitle);

            _lblSubtitle = new Label
            {
                Text = "将本地视频或图片转换为字符帧，在 Windows CMD 窗口中播放",
                AutoSize = true,
                Location = new Point(12, 36)
            };
            Controls.Add(_lblSubtitle);

            // ---- 播放来源 ----
            _grpSource = new GroupBox
            {
                Text = "播放来源",
                Location = new Point(12, 62),
                Size = new Size(616, 150)
            };
            Controls.Add(_grpSource);

            _rbLocal = new RadioButton
            {
                Text = "本地视频或图片",
                Location = new Point(14, 22),
                AutoSize = true,
                Checked = true
            };
            _rbLocal.CheckedChanged += (sender, e) =>
            {
                if (_rbLocal.Checked)
                {
                    _source = SourceMode.Local;
                }
            };
            _grpSource.Controls.Add(_rbLocal);

            _txtPath = new TextBox
            {
                Location = new Point(34, 48),
                Size = new Size(412, 25),
                BorderStyle = BorderStyle.FixedSingle
            };
            _txtPath.TextChanged += (sender, e) =>
            {
                if (_txtPath.TextLength > 0 && !_rbLocal.Checked)
                {
                    _suppressSourceEvents = true;
                    _rbLocal.Checked = true;
                    _suppressSourceEvents = false;
                    _source = SourceMode.Local;
                }
            };
            _grpSource.Controls.Add(_txtPath);

            _btnBrowse = new Button
            {
                Text = "浏览...",
                Location = new Point(454, 47),
                Size = new Size(84, 26)
            };
            _btnBrowse.Click += OnBrowseClick;
            _grpSource.Controls.Add(_btnBrowse);

            _btnClear = new Button
            {
                Text = "清除",
                Location = new Point(544, 47),
                Size = new Size(58, 26)
            };
            _btnClear.Click += OnClearClick;
            _grpSource.Controls.Add(_btnClear);

            _rbBuiltin = new RadioButton
            {
                Text = "内置视频",
                Location = new Point(14, 84),
                AutoSize = true
            };
            _rbBuiltin.CheckedChanged += (sender, e) =>
            {
                if (_rbBuiltin.Checked)
                {
                    _source = SourceMode.Builtin;
                    if (!_suppressSourceEvents)
                    {
                        _ = SelectBuiltinAsync();
                    }
                }
            };
            _grpSource.Controls.Add(_rbBuiltin);

            _btnBadApple = new Button
            {
                Text = "播放内置 Bad Apple 视频",
                Location = new Point(34, 108),
                Size = new Size(210, 28)
            };
            _btnBadApple.Click += OnBadAppleClick;
            _grpSource.Controls.Add(_btnBadApple);

            // ---- 字符帧设置 ----
            _grpOptions = new GroupBox
            {
                Text = "字符帧设置",
                Location = new Point(12, 218),
                Size = new Size(616, 96)
            };
            Controls.Add(_grpOptions);

            _lblColor = new Label
            {
                Text = "上色模式：",
                AutoSize = true,
                Location = new Point(14, 27)
            };
            _grpOptions.Controls.Add(_lblColor);

            _cbColor = new ComboBox
            {
                Location = new Point(100, 22),
                Size = new Size(104, 25),
                DropDownStyle = ComboBoxStyle.DropDownList
            };
            _cbColor.Items.AddRange(new object[] { "局部上色", "灰度", "全彩" });
            _cbColor.SelectedIndex = 0;
            _grpOptions.Controls.Add(_cbColor);

            _lblRamp = new Label
            {
                Text = "字符集：",
                AutoSize = true,
                Location = new Point(220, 27)
            };
            _grpOptions.Controls.Add(_lblRamp);

            _cbRamp = new ComboBox
            {
                Location = new Point(298, 22),
                Size = new Size(104, 25),
                DropDownStyle = ComboBoxStyle.DropDownList
            };
            _cbRamp.Items.AddRange(new object[] { "fine", "classic", "balanced" });
            _cbRamp.SelectedIndex = 0;
            _grpOptions.Controls.Add(_cbRamp);

            _chkFull = new CheckBox
            {
                Text = "CMD 启动后全屏",
                AutoSize = true,
                Location = new Point(14, 58)
            };
            _grpOptions.Controls.Add(_chkFull);

            _chkAudio = new CheckBox
            {
                Text = "同步音频",
                AutoSize = true,
                Location = new Point(176, 58)
            };
            _grpOptions.Controls.Add(_chkAudio);

            // ---- 状态提示 ----
            _grpStatus = new GroupBox
            {
                Text = "状态提示",
                Location = new Point(12, 320),
                Size = new Size(616, 122)
            };
            Controls.Add(_grpStatus);

            _lblCurrent = new Label
            {
                Text = "当前未选择文件",
                AutoSize = true,
                Location = new Point(14, 24)
            };
            _grpStatus.Controls.Add(_lblCurrent);

            _txtStatus = new TextBox
            {
                Location = new Point(14, 46),
                Size = new Size(588, 62),
                Multiline = true,
                ReadOnly = true,
                BackColor = Color.White,
                ForeColor = Color.Black,
                ScrollBars = ScrollBars.Vertical,
                WordWrap = true,
                BorderStyle = BorderStyle.FixedSingle,
                TabStop = false
            };
            _grpStatus.Controls.Add(_txtStatus);

            // ---- 操作按钮 ----
            _btnPlay = new Button
            {
                Text = "开始播放",
                Location = new Point(12, 452),
                Size = new Size(96, 28)
            };
            _btnPlay.Click += OnPlayClick;
            Controls.Add(_btnPlay);

            _btnExport = new Button
            {
                Text = "导出字符帧...",
                Location = new Point(114, 452),
                Size = new Size(122, 28)
            };
            _btnExport.Click += OnExportClick;
            Controls.Add(_btnExport);

            _btnStop = new Button
            {
                Text = "停止播放",
                Location = new Point(242, 452),
                Size = new Size(92, 28),
                Enabled = false
            };
            _btnStop.Click += OnStopClick;
            Controls.Add(_btnStop);

            _btnExit = new Button
            {
                Text = "退出",
                Location = new Point(556, 452),
                Size = new Size(72, 28)
            };
            _btnExit.Click += (sender, e) => Close();
            Controls.Add(_btnExit);

            FormClosing += OnFormClosing;
            SetStatus("就绪。请选择本地视频或图片，或点击“播放内置 Bad Apple 视频”。");
        }

        // ------------------------------------------------------------------
        // 小工具
        // ------------------------------------------------------------------
        private string SelectedColor => _cbColor.SelectedItem as string ?? "局部上色";

        private string SelectedRamp => _cbRamp.SelectedItem as string ?? "fine";

        private void SetStatus(string text)
        {
            if (_txtStatus != null && !_txtStatus.IsDisposed)
            {
                _txtStatus.Text = text;
            }
        }

        private static string NormalizePath(string raw)
        {
            string s = (raw ?? "").Trim().Trim('"');
            if (s.Length == 0)
            {
                return s;
            }
            try
            {
                return Path.GetFullPath(s);
            }
            catch
            {
                return s;
            }
        }

        private bool IsPlaying
        {
            get
            {
                Process p = _playProc;
                if (p == null)
                {
                    return false;
                }
                try
                {
                    return !p.HasExited;
                }
                catch
                {
                    return false;
                }
            }
        }

        private bool EnsureBackend()
        {
            if (File.Exists(_backendPath))
            {
                return true;
            }
            string msg = "找不到 ascii_backend.exe，请确认它与窗口程序位于同一目录。";
            SetStatus("错误：" + msg);
            MessageBox.Show(this, msg, "缺少播放组件", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return false;
        }

        // ------------------------------------------------------------------
        // 媒体探测（调用未修改的 ascii_frames.py，经由 ascii_backend.exe --probe）
        // ------------------------------------------------------------------
        private string ProbeKey(string path)
        {
            try
            {
                FileInfo fi = new FileInfo(path);
                if (fi.Exists)
                {
                    return path + "|" + fi.Length + "|" + fi.LastWriteTimeUtc.Ticks;
                }
            }
            catch
            {
            }
            return path;
        }

        private Task<ProbeResult> ProbeCachedAsync(string path)
        {
            string key = ProbeKey(path);
            lock (_probeResults)
            {
                if (_probeResults.TryGetValue(key, out ProbeResult cached))
                {
                    return Task.FromResult(cached);
                }
                if (_probeTasks.TryGetValue(key, out Task<ProbeResult> running))
                {
                    return running;
                }
            }
            Task<ProbeResult> task = ProbeSerializedAsync(path, key);
            lock (_probeResults)
            {
                _probeTasks[key] = task;
            }
            return task;
        }

        private async Task<ProbeResult> ProbeSerializedAsync(string path, string key)
        {
            await _probeGate.WaitAsync().ConfigureAwait(false);
            ProbeResult result;
            try
            {
                result = await Task.Run(() => RunProbe(path)).ConfigureAwait(false);
            }
            finally
            {
                _probeGate.Release();
            }
            lock (_probeResults)
            {
                _probeResults[key] = result;
                _probeTasks.Remove(key);
            }
            return result;
        }

        private ProbeResult RunProbe(string path)
        {
            ProcessStartInfo psi = new ProcessStartInfo
            {
                FileName = _backendPath,
                WorkingDirectory = _exeDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };
            psi.ArgumentList.Add("--probe");
            psi.ArgumentList.Add(path);
            try
            {
                using (Process p = Process.Start(psi))
                {
                    Task<string> errTask = p.StandardError.ReadToEndAsync();
                    string stdout = p.StandardOutput.ReadToEnd();
                    p.WaitForExit();
                    _ = errTask.Result;
                    foreach (string raw in stdout.Split('\n'))
                    {
                        string line = raw.TrimEnd('\r');
                        if (line.StartsWith("RESULT\t", StringComparison.Ordinal))
                        {
                            string[] parts = line.Split(new[] { '\t' }, 3);
                            if (parts.Length == 3)
                            {
                                return new ProbeResult { Ok = true, Kind = parts[1], Desc = parts[2] };
                            }
                        }
                        else if (line.StartsWith("ERROR\t", StringComparison.Ordinal))
                        {
                            return new ProbeResult { Ok = false, Error = line.Substring(6).Trim() };
                        }
                    }
                    return new ProbeResult { Ok = false, Error = "读取文件信息失败（退出码 " + p.ExitCode + "）" };
                }
            }
            catch (Exception ex)
            {
                return new ProbeResult { Ok = false, Error = "无法调用后端组件：" + ex.Message };
            }
        }

        private async Task PrefetchBuiltinAsync()
        {
            if (!File.Exists(_builtinPath))
            {
                return;
            }
            try
            {
                await ProbeCachedAsync(_builtinPath);
            }
            catch
            {
            }
        }

        // ------------------------------------------------------------------
        // 选择与校验
        // ------------------------------------------------------------------
        private async void OnBrowseClick(object sender, EventArgs e)
        {
            using (OpenFileDialog dlg = new OpenFileDialog())
            {
                dlg.Title = "选择本地视频或图片";
                dlg.Filter =
                    "视频和图片文件|*.mp4;*.mkv;*.avi;*.mov;*.webm;*.flv;*.wmv;*.m4v;*.mpeg;*.mpg;*.ts;*.3gp;*.ogv;*.png;*.jpg;*.jpeg;*.bmp;*.webp;*.tif;*.tiff|" +
                    "视频文件|*.mp4;*.mkv;*.avi;*.mov;*.webm;*.flv;*.wmv;*.m4v;*.mpeg;*.mpg;*.ts;*.3gp;*.ogv|" +
                    "图片文件|*.png;*.jpg;*.jpeg;*.bmp;*.webp;*.tif;*.tiff|" +
                    "所有文件|*.*";
                dlg.CheckFileExists = true;
                dlg.CheckPathExists = true;
                dlg.RestoreDirectory = true;
                if (dlg.ShowDialog(this) != DialogResult.OK)
                {
                    return;
                }
                _txtPath.Text = dlg.FileName;
                await ValidateLocalAsync(dlg.FileName);
            }
        }

        private void OnClearClick(object sender, EventArgs e)
        {
            _txtPath.Text = "";
            _lblCurrent.Text = "当前未选择文件";
            SetStatus("已清除所选文件。");
        }

        private async Task ValidateLocalAsync(string raw)
        {
            string path = NormalizePath(raw);
            if (!File.Exists(path))
            {
                _lblCurrent.Text = "文件不存在";
                SetStatus("错误：找不到文件：" + path);
                return;
            }
            SetStatus("正在读取文件信息：" + Path.GetFileName(path) + " ...");
            ProbeResult r = await ProbeCachedAsync(path);
            if (IsDisposed)
            {
                return;
            }
            if (r.Ok)
            {
                _lblCurrent.Text = "本地文件：" + Path.GetFileName(path) + "（" + r.Desc + "）";
                SetStatus("已选择：" + path + "（" + r.Desc + "）");
            }
            else
            {
                _lblCurrent.Text = "无法识别的媒体文件";
                SetStatus("错误：" + r.Error);
            }
        }

        private async Task SelectBuiltinAsync()
        {
            if (!File.Exists(_builtinPath))
            {
                _lblCurrent.Text = "内置文件缺失";
                SetStatus("错误：找不到内置视频资源 resources\\" + BuiltinName);
                return;
            }
            SetStatus("正在读取文件信息：" + BuiltinName + " ...");
            ProbeResult r = await ProbeCachedAsync(_builtinPath);
            if (IsDisposed)
            {
                return;
            }
            if (r.Ok)
            {
                _lblCurrent.Text = "内置文件：" + BuiltinName + "（" + r.Desc + "）";
                SetStatus("已选择内置资源：" + _builtinPath);
            }
            else
            {
                _lblCurrent.Text = "内置文件不可用";
                SetStatus("错误：" + r.Error);
            }
        }

        private async Task<ResolvedTarget> ResolveTargetAsync(SourceMode mode)
        {
            if (mode == SourceMode.Builtin)
            {
                if (!File.Exists(_builtinPath))
                {
                    string msg = "找不到内置视频：resources\\" + BuiltinName + "。请确认资源文件夹与程序位于同一目录。";
                    SetStatus("错误：" + msg);
                    MessageBox.Show(this, msg, "文件缺失", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return null;
                }
                return new ResolvedTarget { Path = _builtinPath, Label = "内置 Bad Apple" };
            }

            string raw = (_txtPath.Text ?? "").Trim().Trim('"');
            if (raw.Length == 0)
            {
                string msg = "请先选择本地视频或图片文件，或选择内置 Bad Apple 视频。";
                SetStatus("错误：" + msg);
                MessageBox.Show(this, msg, "未选择文件", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return null;
            }
            string path = NormalizePath(raw);
            if (!File.Exists(path))
            {
                string msg = "找不到文件：" + path;
                SetStatus("错误：" + msg);
                MessageBox.Show(this, msg, "文件缺失", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return null;
            }
            SetStatus("正在读取文件信息：" + Path.GetFileName(path) + " ...");
            ProbeResult r = await ProbeCachedAsync(path);
            if (IsDisposed)
            {
                return null;
            }
            if (!r.Ok)
            {
                SetStatus("错误：" + r.Error);
                MessageBox.Show(this, r.Error, "格式不支持", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return null;
            }
            _lblCurrent.Text = "本地文件：" + Path.GetFileName(path) + "（" + r.Desc + "）";
            return new ResolvedTarget { Path = path, Label = Path.GetFileName(path) };
        }

        // ------------------------------------------------------------------
        // 播放
        // ------------------------------------------------------------------
        private async void OnPlayClick(object sender, EventArgs e)
        {
            await StartPlaybackAsync(_source);
        }

        private async void OnBadAppleClick(object sender, EventArgs e)
        {
            _suppressSourceEvents = true;
            _rbBuiltin.Checked = true;
            _suppressSourceEvents = false;
            _source = SourceMode.Builtin;
            await StartPlaybackAsync(SourceMode.Builtin);
        }

        private async Task StartPlaybackAsync(SourceMode mode)
        {
            if (IsPlaying)
            {
                SetStatus("已有播放窗口正在运行，请先关闭该窗口或点击“停止播放”。");
                return;
            }
            if (_launching)
            {
                return;
            }
            _launching = true;
            try
            {
                if (!EnsureBackend())
                {
                    return;
                }
                ResolvedTarget target = await ResolveTargetAsync(mode);
                if (target == null || IsDisposed)
                {
                    return;
                }

                ProcessStartInfo psi = new ProcessStartInfo
                {
                    FileName = _backendPath,
                    WorkingDirectory = _exeDir,
                    UseShellExecute = false,
                    CreateNoWindow = false
                };
                psi.ArgumentList.Add(target.Path);
                psi.ArgumentList.Add("--auto-start");
                psi.ArgumentList.Add("--no-prompt");
                psi.ArgumentList.Add("--ramp");
                psi.ArgumentList.Add(SelectedRamp);
                psi.ArgumentList.Add("--max-cols");
                psi.ArgumentList.Add("320");
                psi.ArgumentList.Add("--max-rows");
                psi.ArgumentList.Add("160");
                if (SelectedColor == "灰度")
                {
                    psi.ArgumentList.Add("--gray");
                }
                else if (SelectedColor == "全彩")
                {
                    psi.ArgumentList.Add("--full-color");
                }
                else
                {
                    psi.ArgumentList.Add("--color");
                }
                if (_chkAudio.Checked)
                {
                    psi.ArgumentList.Add("--audio");
                }
                if (!_chkFull.Checked)
                {
                    psi.ArgumentList.Add("--no-fullscreen");
                }

                SetStatus("正在打开 CMD 窗口播放：" + target.Label);
                Process proc;
                try
                {
                    proc = Process.Start(psi);
                }
                catch (Exception ex)
                {
                    string msg = "启动 CMD 窗口失败：" + ex.Message;
                    SetStatus("错误：" + msg);
                    MessageBox.Show(this, msg, "启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return;
                }
                if (proc == null)
                {
                    const string msg = "启动 CMD 窗口失败：未能创建进程。";
                    SetStatus("错误：" + msg);
                    MessageBox.Show(this, msg, "启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return;
                }

                _playProc = proc;
                _playLabel = target.Label;
                _stopRequested = false;
                _btnPlay.Enabled = false;
                _btnStop.Enabled = true;
                _ = WatchPlaybackAsync(proc, target.Label);
            }
            finally
            {
                _launching = false;
            }
        }

        private async Task WatchPlaybackAsync(Process proc, string label)
        {
            int code = -1;
            try
            {
                await Task.Run(() => proc.WaitForExit());
                code = proc.ExitCode;
            }
            catch
            {
            }
            if (IsDisposed)
            {
                return;
            }
            if (!ReferenceEquals(_playProc, proc))
            {
                return;
            }
            bool stoppedByButton = _stopRequested;
            _playProc = null;
            _stopRequested = false;
            _btnPlay.Enabled = true;
            _btnStop.Enabled = false;

            if (stoppedByButton || code == 0 || code == unchecked((int)0xC000013A) || code == -1073741510)
            {
                SetStatus("播放窗口已关闭：" + label + "。");
            }
            else if (code == 1)
            {
                SetStatus("播放失败，请查看 CMD 窗口中的错误提示：" + label + "。");
            }
            else
            {
                SetStatus("播放窗口已结束（退出码 " + code + "）：" + label + "。");
            }
        }

        private void OnStopClick(object sender, EventArgs e)
        {
            Process proc = _playProc;
            if (proc == null)
            {
                SetStatus("当前没有正在运行的播放窗口。");
                return;
            }
            bool exited;
            try
            {
                exited = proc.HasExited;
            }
            catch
            {
                exited = true;
            }
            if (exited)
            {
                SetStatus("当前没有正在运行的播放窗口。");
                return;
            }
            try
            {
                _stopRequested = true;
                proc.Kill();
                SetStatus("已请求停止播放，正在关闭 CMD 窗口。");
            }
            catch (Exception ex)
            {
                _stopRequested = false;
                SetStatus("错误：停止播放失败：" + ex.Message);
            }
        }

        // ------------------------------------------------------------------
        // 导出纯文本字符帧
        // ------------------------------------------------------------------
        private async void OnExportClick(object sender, EventArgs e)
        {
            if (_exporting)
            {
                return;
            }
            if (!EnsureBackend())
            {
                return;
            }
            ResolvedTarget target = await ResolveTargetAsync(_source);
            if (target == null || IsDisposed)
            {
                return;
            }

            string outDir;
            using (FolderBrowserDialog dlg = new FolderBrowserDialog())
            {
                dlg.Description = "选择字符帧输出文件夹";
                dlg.UseDescriptionForTitle = true;
                dlg.ShowNewFolderButton = true;
                if (dlg.ShowDialog(this) != DialogResult.OK)
                {
                    return;
                }
                outDir = dlg.SelectedPath;
            }
            if (string.IsNullOrEmpty(outDir))
            {
                return;
            }

            _exporting = true;
            _btnExport.Enabled = false;
            SetStatus("正在转换字符帧：" + target.Label + " ...");

            string ramp = SelectedRamp;
            ExportResult result = await Task.Run(() => RunExport(target.Path, outDir, ramp,
                n => ReportExportProgress(n)));
            if (IsDisposed)
            {
                return;
            }
            _exporting = false;
            _btnExport.Enabled = true;
            if (result.Ok)
            {
                SetStatus("导出完成：共 " + result.Count + " 个文本字符帧，保存在 " + outDir);
                MessageBox.Show(this, "已导出 " + result.Count + " 个文本字符帧：\n" + outDir,
                    "导出完成", MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
            else
            {
                SetStatus("错误：导出字符帧失败：" + result.Error);
                MessageBox.Show(this, result.Error, "导出失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
        }

        private void ReportExportProgress(int count)
        {
            if (IsDisposed)
            {
                return;
            }
            try
            {
                BeginInvoke(new Action(() =>
                {
                    if (!IsDisposed && _exporting)
                    {
                        SetStatus("已转换 " + count + " 帧...");
                    }
                }));
            }
            catch
            {
            }
        }

        private ExportResult RunExport(string path, string outDir, string ramp, Action<int> progress)
        {
            ProcessStartInfo psi = new ProcessStartInfo
            {
                FileName = _backendPath,
                WorkingDirectory = _exeDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };
            psi.ArgumentList.Add("--export");
            psi.ArgumentList.Add(path);
            psi.ArgumentList.Add(outDir);
            psi.ArgumentList.Add("--ramp");
            psi.ArgumentList.Add(ramp);
            try
            {
                using (Process p = Process.Start(psi))
                {
                    Task<string> errTask = p.StandardError.ReadToEndAsync();
                    int done = 0;
                    int lastReported = 0;
                    string error = null;
                    string line;
                    while ((line = p.StandardOutput.ReadLine()) != null)
                    {
                        if (line.StartsWith("PROGRESS\t", StringComparison.Ordinal))
                        {
                            if (int.TryParse(line.Substring(9).Trim(), out int n))
                            {
                                if (n - lastReported >= 30)
                                {
                                    lastReported = n;
                                    progress(n);
                                }
                            }
                        }
                        else if (line.StartsWith("DONE\t", StringComparison.Ordinal))
                        {
                            int.TryParse(line.Substring(5).Trim(), out done);
                        }
                        else if (line.StartsWith("ERROR\t", StringComparison.Ordinal))
                        {
                            error = line.Substring(6).Trim();
                        }
                    }
                    WaitForExitSafe(p);
                    _ = errTask.Result;
                    if (p.ExitCode == 0 && error == null)
                    {
                        return new ExportResult { Ok = true, Count = done };
                    }
                    if (string.IsNullOrEmpty(error))
                    {
                        error = "转换失败（退出码 " + p.ExitCode + "）";
                    }
                    return new ExportResult { Ok = false, Error = error };
                }
            }
            catch (Exception ex)
            {
                return new ExportResult { Ok = false, Error = "无法调用后端组件：" + ex.Message };
            }
        }

        private static void WaitForExitSafe(Process p)
        {
            try
            {
                p.WaitForExit();
            }
            catch
            {
            }
        }

        // ------------------------------------------------------------------
        // 关闭窗口
        // ------------------------------------------------------------------
        private void OnFormClosing(object sender, FormClosingEventArgs e)
        {
            Process proc = _playProc;
            if (proc != null)
            {
                try
                {
                    if (!proc.HasExited)
                    {
                        proc.Kill();
                    }
                }
                catch
                {
                }
            }
            _playProc = null;
        }
    }
}
