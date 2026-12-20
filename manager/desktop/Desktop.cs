using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net.Http;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using Forms = System.Windows.Forms;
using Drawing = System.Drawing;

[assembly: AssemblyTitle("Model Desk")]
[assembly: AssemblyDescription("Local AI model management desktop card")]
[assembly: AssemblyVersion("0.7.1.0")]
[assembly: AssemblyFileVersion("0.7.1.0")]

namespace ModelDesk {
 public static class Program {
  static Mutex singleton;
  static EventWaitHandle wakeup;
  static EventWaitHandle exitSignal;
  static RegisteredWaitHandle listener;
  static RegisteredWaitHandle exitListener;
  [STAThread] public static void Main(string[] args) {
   try {
    string root = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
    int port = 8765;
    bool diagnostic = args.Contains("--diagnostic");
    for(int i=0;i<args.Length;i++) {
     if(args[i]=="--workspace" && i+1<args.Length) root=Path.GetFullPath(args[++i]);
     else if(args[i]=="--port" && i+1<args.Length) port=int.Parse(args[++i]);
    }
    if(port<1024 || port>65535) throw new Exception("端口范围应为 1024–65535");
    root=Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar);
    string key;
    using(var sha=SHA256.Create()) key=BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(root.ToLowerInvariant()+":"+port))).Replace("-","").Substring(0,20);
    bool created;
    singleton=new Mutex(true,"Local\\ModelDesk-"+key,out created);
    wakeup=new EventWaitHandle(false,EventResetMode.AutoReset,"Local\\ModelDesk-Wake-"+key);
    exitSignal=new EventWaitHandle(false,EventResetMode.AutoReset,"Local\\ModelDesk-Exit-"+key);
    if(!created) { if(args.Contains("--exit"))exitSignal.Set();else wakeup.Set();exitSignal.Dispose();wakeup.Dispose();singleton.Dispose();return; }
    if(args.Contains("--exit")){exitSignal.Dispose();wakeup.Dispose();singleton.ReleaseMutex();singleton.Dispose();return;}
    var app=new Application { ShutdownMode=ShutdownMode.OnMainWindowClose };
    var desk=new Desk(root,port,diagnostic);
    listener=ThreadPool.RegisterWaitForSingleObject(wakeup,delegate { app.Dispatcher.BeginInvoke(new Action(desk.ShowCard)); },null,Timeout.Infinite,false);
    exitListener=ThreadPool.RegisterWaitForSingleObject(exitSignal,delegate { app.Dispatcher.BeginInvoke(new Action(async()=>await desk.Quit())); },null,Timeout.Infinite,false);
    app.DispatcherUnhandledException += (s,e) => { desk.Report(e.Exception);e.Handled=true; };
    app.Run(desk.Window);
    exitListener.Unregister(null);listener.Unregister(null);exitSignal.Dispose();wakeup.Dispose();singleton.ReleaseMutex();singleton.Dispose();
   } catch(Exception e) { MessageBox.Show(e.Message,"Model Desk 启动失败",MessageBoxButton.OK,MessageBoxImage.Error); }
  }
 }

 public sealed class Desk {
  public readonly Window Window;
  readonly string root, endpoint;
  readonly int port;
  readonly bool diagnostic;
  readonly HttpClient client;
  readonly JavaScriptSerializer json=new JavaScriptSerializer { MaxJsonLength=16*1024*1024 };
  readonly DispatcherTimer timer=new DispatcherTimer { Interval=TimeSpan.FromSeconds(1) };
  readonly DispatcherTimer appearanceSaveTimer=new DispatcherTimer { Interval=TimeSpan.FromMilliseconds(350) };
  readonly Dictionary<string,FrameworkElement> panels=new Dictionary<string,FrameworkElement>();
  readonly Dictionary<string,Button> tabs=new Dictionary<string,Button>();
  readonly List<Tuple<double,double?,double?,double?,double?>> points=new List<Tuple<double,double?,double?,double?,double?>>();
  readonly HashSet<string> expandedModels=new HashSet<string>();
  string modelRenderKey="",modelCategory="";
  readonly Brush teal=new SolidColorBrush(Color.FromRgb(109,213,178));
  readonly Brush muted=new SolidColorBrush(Color.FromRgb(147,171,168));
  readonly Brush background=new SolidColorBrush(Color.FromRgb(18,39,39));
  readonly Brush surface=new SolidColorBrush(Color.FromRgb(28,52,51));
  readonly Forms.NotifyIcon tray;
  Dictionary<string,object> state;
  Process ownedServer;
  string token="",active="overview",toast="";
  DateTime toastUntil=DateTime.MinValue;
  bool polling,quitting,starting,settingsDirty;

  T Control<T>(string name) where T:FrameworkElement { return (T)Window.FindName(name); }
  static Dictionary<string,object> Dict(object v) { return v as Dictionary<string,object> ?? new Dictionary<string,object>(); }
  static object Get(object v,string key) { object value;return Dict(v).TryGetValue(key,out value)?value:null; }
  static string Str(object v) { return v==null?"":Convert.ToString(v,CultureInfo.InvariantCulture); }
  static object[] Items(object v) { return v as object[] ?? (v is ArrayList?((ArrayList)v).ToArray():new object[0]); }
  static double? Num(object v) { double n;return v!=null && double.TryParse(Str(v),NumberStyles.Float,CultureInfo.InvariantCulture,out n) && !double.IsNaN(n) && !double.IsInfinity(n)?(double?)n:null; }
  static bool Bool(object v) { return v is bool && (bool)v; }
  static string FileSize(object value) {
   var size=Num(value);
   if(!size.HasValue || double.IsNaN(size.Value) || double.IsInfinity(size.Value) || size.Value<0) return "—";
   var bytes=size.Value;
   if(bytes>=1073741824d) return GiB(bytes)+" GiB";
   if(bytes>=1048576d) return (bytes/1048576d).ToString("0.0",CultureInfo.InvariantCulture)+" MiB";
   if(bytes>=1024d) return (bytes/1024d).ToString("0.0",CultureInfo.InvariantCulture)+" KiB";
   return bytes.ToString("0",CultureInfo.InvariantCulture)+" B";
  }
  static string GiB(object v) { var n=Num(v);return n.HasValue?(n.Value/1073741824d).ToString("0.0",CultureInfo.InvariantCulture):"—"; }
  static string Percent(object v) { var n=Num(v);return n.HasValue?n.Value.ToString("0",CultureInfo.InvariantCulture)+"%":"—"; }
  static string Clock(object v) { var n=Num(v);return n.HasValue?new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc).AddSeconds(n.Value).ToLocalTime().ToString("HH:mm:ss"):"—"; }
  static string TypeName(string k) { string[] keys={"llm","vision","image","video","audio","embedding","rerank"};string[] vals={"语言","视觉","图像","视频","语音","向量","重排"};int i=Array.IndexOf(keys,k);return i<0?"待分类":vals[i]; }
  static string JobName(string k) { switch(k) {case "model_delete":return "删除模型";case "model_start":return "启动模型";case "model_stop":return "停止模型";case "scan":return "扫描模型库";case "hash":return "计算 SHA-256";case "load":return "加载模型";case "unload":return "卸载模型";case "probe":return "检查后端";case "backend_start":return "启动后端";case "backend_stop":return "停止后端";default:return k;} }
  static string JobState(string k) { switch(k) {case "queued":return "排队中";case "running":return "执行中";case "waiting":return "等待资源";case "succeeded":return "已完成";case "failed":return "失败";case "interrupted":return "已中断";case "cancelled":return "已取消";default:return k;} }

  public Desk(string workspace,int apiPort,bool isDiagnostic) {
   root=workspace;port=apiPort;endpoint="http://127.0.0.1:"+port;diagnostic=isDiagnostic;
   Directory.CreateDirectory(Path.Combine(root,"data"));Directory.CreateDirectory(Path.Combine(root,"configs"));
   foreach(string dir in new[]{"llm","vision","image","video","audio","embedding","rerank"}) Directory.CreateDirectory(Path.Combine(root,"shared",dir));
   client=new HttpClient(new HttpClientHandler { UseProxy=false }) { Timeout=TimeSpan.FromSeconds(8) };
   using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("Card.xaml")) Window=(Window)XamlReader.Load(stream);
   using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("app.ico")) {
    var decoder=new IconBitmapDecoder(stream,BitmapCreateOptions.PreservePixelFormat,BitmapCacheOption.OnLoad);Window.Icon=decoder.Frames[0];
   }
   foreach(string name in new[]{"Overview","Models","Backends","Jobs","Settings"}) {
    var key=name.ToLowerInvariant();panels[key]=Control<FrameworkElement>(name+"Panel");tabs[key]=Control<Button>("Tab"+name);string captured=key;
    tabs[key].Click+=(s,e)=>SelectPage(captured);
   }
   Control<Grid>("DragArea").MouseLeftButtonDown+=(s,e)=>{if(e.OriginalSource is TextBlock || e.OriginalSource==s || e.OriginalSource is Border) { try{Window.DragMove();SaveWindow();}catch(InvalidOperationException){} }};
   Control<Button>("PinButton").Click+=(s,e)=>TogglePin();
   Control<Button>("TrayButton").Click+=(s,e)=>Window.Hide();
   Control<Button>("MenuButton").Click+=(s,e)=>OpenMenu();
   Control<Button>("ScanButton").Click+=async(s,e)=>await Job("scan",new{});
   Control<Button>("FolderButton").Click+=(s,e)=>OpenFolder();
    Control<Button>("OpenLoRAButton").Click+=async(s,e)=>{
        try{
            var resp=await Api("/api/tools/lora/open",new{});
            var url=Str(Get(resp,"url"));
            if(url!="") Process.Start(new ProcessStartInfo(url){UseShellExecute=true});
        }catch(Exception ex){Report(ex);}
    };
   Control<Button>("SaveSettingsButton").Click+=async(s,e)=>await SaveSettings();
   Control<Button>("ClearJobsButton").Click+=async(s,e)=>await ClearJobs();
   Control<ComboBox>("RefreshIntervalInput").SelectionChanged+=(s,e)=>settingsDirty=true;
   Control<TextBox>("ModelSearch").TextChanged+=(s,e)=>RenderModels();
   foreach(string name in new[]{"ReserveInput","SystemReserveInput","XinferenceInput","ComfyInput"}) Control<TextBox>(name).TextChanged+=(s,e)=>settingsDirty=true;
   Control<CheckBox>("XinferenceEnabled").Click+=(s,e)=>settingsDirty=true;Control<CheckBox>("ComfyEnabled").Click+=(s,e)=>settingsDirty=true;
   Window.Closing+=(s,e)=>{if(!quitting){e.Cancel=true;Window.Hide();SaveWindow();}};
   Window.Closed+=(s,e)=>{timer.Stop();appearanceSaveTimer.Stop();tray.Visible=false;tray.Dispose();client.Dispose();};
   Window.KeyDown+=(s,e)=>{if(e.Key==Key.Escape)Window.Hide();};
   tray=new Forms.NotifyIcon { Text="Model Desk · 本地模型工作台",Visible=true };
   using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("app.ico")) tray.Icon=new Drawing.Icon(stream);
   tray.DoubleClick+=(s,e)=>ShowCard();
   var menu=new Forms.ContextMenuStrip();
   menu.Items.Add("显示桌面卡片",null,(s,e)=>ShowCard());
   menu.Items.Add("恢复卡片不透明",null,(s,e)=>{Control<Slider>("TransparencySlider").Value=0;ShowCard();});
   menu.Items.Add("打开模型目录",null,(s,e)=>OpenFolder());
   menu.Items.Add("打开网页管理",null,(s,e)=>OpenWeb());
   menu.Items.Add(new Forms.ToolStripSeparator());
   menu.Items.Add("退出 Model Desk",null,async(s,e)=>await Quit());tray.ContextMenuStrip=menu;
   RestoreWindow();ApplyTransparency();SelectPage("overview");
   appearanceSaveTimer.Tick+=(s,e)=>{appearanceSaveTimer.Stop();SaveWindow();};
   Control<Slider>("TransparencySlider").ValueChanged+=(s,e)=>{ApplyTransparency();appearanceSaveTimer.Stop();appearanceSaveTimer.Start();};
   Control<Button>("ResetTransparencyButton").Click+=(s,e)=>Control<Slider>("TransparencySlider").Value=0;
   foreach(string name in new[]{"HistoryCanvas","PowerHistoryCanvas"}) {
    Control<Canvas>(name).SizeChanged+=(s,e)=>DrawHistory();
    Control<Canvas>(name).MouseMove+=ShowHistoryValue;
   }
   timer.Tick+=async(s,e)=>await Poll();
   Window.Loaded+=async(s,e)=>{await StartBackend();timer.Start();};
  }

  void OpenFolder() { try { Process.Start(new ProcessStartInfo("explorer.exe","\""+Path.Combine(root,"shared")+"\""){UseShellExecute=true}); }catch(Exception e){Report(e);} }
  void OpenWeb() { try {Process.Start(new ProcessStartInfo(endpoint){UseShellExecute=true});}catch(Exception e){Report(e);} }
  public void ShowCard() { Window.Show();Window.WindowState=WindowState.Normal;Window.Activate(); }
  void TogglePin() {Window.Topmost=!Window.Topmost;Control<Button>("PinButton").Content=Window.Topmost?"◆":"◇";Control<Button>("PinButton").ToolTip=Window.Topmost?"取消置顶":"置顶桌面卡片";SaveWindow();}
  void OpenMenu() {
   var m=new ContextMenu();
   Action<string,Action> add=(name,action)=>{var i=new MenuItem { Header=name };i.Click+=(s,e)=>action();m.Items.Add(i);};
   add(Window.Topmost?"取消置顶":"置顶卡片",TogglePin);
   add("调整卡片透明度",()=>SelectPage("settings"));
   add("打开模型目录",OpenFolder);add("打开网页管理",OpenWeb);
   add("重新连接服务",async()=>await StartBackend());
   add("退出 Model Desk",async()=>await Quit());
   m.PlacementTarget=Control<Button>("MenuButton");m.IsOpen=true;
  }
  void RestoreWindow() {
   var area=SystemParameters.WorkArea;Window.Height=Math.Max(500,Math.Min(740,area.Height-30));Window.MinHeight=Math.Min(570,Window.Height);
   Window.Left=area.Right-Window.Width-20;Window.Top=area.Bottom-Window.Height-15;
   try {
    string path=Path.Combine(root,"configs","desktop.json");if(!File.Exists(path))return;
    var c=json.DeserializeObject(File.ReadAllText(path,Encoding.UTF8));var x=Num(Get(c,"left"));var y=Num(Get(c,"top"));
    if(x.HasValue)Window.Left=Math.Max(area.Left,Math.Min(area.Right-Window.Width,x.Value));
    if(y.HasValue)Window.Top=Math.Max(area.Top,Math.Min(area.Bottom-Window.Height,y.Value));
    if(Bool(Get(c,"topmost"))){Window.Topmost=true;Control<Button>("PinButton").Content="◆";}
    var opacity=Num(Get(c,"opacity"));if(opacity.HasValue)Control<Slider>("TransparencySlider").Value=Math.Round((1-Math.Max(.3,Math.Min(1,opacity.Value)))*100);
   } catch(Exception e){Log(e.Message);}
  }
  void ApplyTransparency() { double value=Control<Slider>("TransparencySlider").Value;Window.Opacity=1-value/100;Control<TextBlock>("TransparencyValue").Text=value.ToString("0",CultureInfo.InvariantCulture)+"%"; }
  void SaveWindow() { try {File.WriteAllText(Path.Combine(root,"configs","desktop.json"),json.Serialize(new{left=Window.Left,top=Window.Top,topmost=Window.Topmost,opacity=Window.Opacity}),Encoding.UTF8);}catch(Exception e){Log(e.Message);} }
  void Log(string text) {try{File.AppendAllText(Path.Combine(root,"data","desktop.log"),DateTime.Now.ToString("s")+" "+text+Environment.NewLine,Encoding.UTF8);}catch{} }
  public void Report(Exception e) {Log(e.ToString());Notify(e.Message);}
  void Notify(string text) {toast=text;toastUntil=DateTime.Now.AddSeconds(8);Control<TextBlock>("FooterText").Text=text;Control<TextBlock>("FooterText").ToolTip=text;}

  async Task<object> Api(string path,object body=null) {
   using(var req=new HttpRequestMessage(body==null?HttpMethod.Get:HttpMethod.Post,endpoint+path)) {
    if(body!=null) {req.Headers.Add("X-Desk-Token",token);req.Content=new StringContent(json.Serialize(body),Encoding.UTF8,"application/json");}
    using(var deletionClient=path.StartsWith("/api/models/delete",StringComparison.Ordinal)?new HttpClient(new HttpClientHandler {UseProxy=false}) {Timeout=TimeSpan.FromMinutes(2)}:null)
    using(var res=await (deletionClient??client).SendAsync(req)) {string text=await res.Content.ReadAsStringAsync();object data=json.DeserializeObject(text);if(!res.IsSuccessStatusCode)throw new Exception(Str(Get(data,"error")));return data;}
   }
  }
  void CheckWorkspace(object response) {
   string actual=Str(Get(response,"root"));
   if(!string.Equals(Path.GetFullPath(actual).TrimEnd('\\'),root,StringComparison.OrdinalIgnoreCase))throw new InvalidOperationException("端口被另一个工作空间占用，请通过 --port 指定其他端口。");
  }
  async Task StartBackend() {
   if(starting)return;starting=true;
   Control<TextBlock>("ConnectionText").Text="正在连接本地服务…";
   try {
    object existing=null;
    try {existing=await Api("/api/state");}catch(HttpRequestException){}catch(TaskCanceledException){}
    if(existing!=null){CheckWorkspace(existing);state=Dict(existing);token=Str(Get(state,"token"));await Poll();return;}
    string runtime=await Task.Run(()=>ExtractPayload());
    if(ownedServer!=null && !ownedServer.HasExited)throw new Exception("后台正在启动，请稍后重试连接。");
    var info=new ProcessStartInfo(Path.Combine(runtime,"tools","python","python.exe"),"\""+Path.Combine(runtime,"manager","app.py")+"\" --root \""+root+"\" --port "+port) {
     WorkingDirectory=root,UseShellExecute=false,CreateNoWindow=true,WindowStyle=ProcessWindowStyle.Hidden,RedirectStandardOutput=true,RedirectStandardError=true
    };
    ownedServer=Process.Start(info);
    ownedServer.OutputDataReceived+=(s,e)=>{if(e.Data!=null)Log(e.Data);};ownedServer.ErrorDataReceived+=(s,e)=>{if(e.Data!=null)Log(e.Data);};ownedServer.BeginOutputReadLine();ownedServer.BeginErrorReadLine();
    bool ready=false;
    for(int i=0;i<40;i++) {
     await Task.Delay(400);
     if(ownedServer.HasExited)throw new Exception("后台服务未能启动，请查看 data\\desktop.log。");
     try {var response=await Api("/api/state");CheckWorkspace(response);ready=true;break;}catch(HttpRequestException){}catch(TaskCanceledException){}
    }
    if(!ready)throw new Exception("启动超时，请查看后台日志。");
    await Poll();
   } catch(Exception e){Control<TextBlock>("ConnectionText").Text="服务未连接";Report(e);}
   finally{starting=false;}
  }
  string ExtractPayload() {
   string dest=Path.Combine(root,"data","desktop-runtime",PayloadInfo.Version);
   string marker=Path.Combine(dest,".complete");
   if(File.Exists(marker) && File.Exists(Path.Combine(dest,"tools","python","python.exe")) && File.Exists(Path.Combine(dest,"manager","app.py")))return dest;
   Directory.CreateDirectory(dest);
   using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
   using(var zip=new ZipArchive(stream,ZipArchiveMode.Read)) {
    foreach(var entry in zip.Entries) {
     string target=Path.GetFullPath(Path.Combine(dest,entry.FullName.Replace('/',Path.DirectorySeparatorChar)));
     if(!target.StartsWith(Path.GetFullPath(dest)+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new Exception("封装文件路径无效");
     if(string.IsNullOrEmpty(entry.Name)){Directory.CreateDirectory(target);continue;}
     Directory.CreateDirectory(Path.GetDirectoryName(target));
     using(var input=entry.Open())using(var output=File.Create(target))input.CopyTo(output);
    }
   }
   File.WriteAllText(marker,PayloadInfo.Version,Encoding.UTF8);return dest;
  }
  async Task Poll() {
   if(polling||quitting)return;polling=true;
   try {
    var next=await Api("/api/state");CheckWorkspace(next);state=Dict(next);token=Str(Get(state,"token"));
    object telemetry=Get(state,"telemetry"),hardware=Get(state,"hardware");
    var gpus=Items(Get(telemetry,"gpus"));object gpu=gpus.Length>0?gpus[0]:null;object ram=Get(telemetry,"system_memory"),disk=Get(telemetry,"disk");
    double? timestamp=Num(Get(telemetry,"ts"));bool fresh=timestamp.HasValue && DateTime.UtcNow.Subtract(new DateTime(1970,1,1)).TotalSeconds-timestamp.Value<25;
    var interval=TimeSpan.FromSeconds(Num(Get(Get(state,"settings"),"refresh_seconds"))??1);
    if(timer.Interval!=interval)timer.Interval=interval;
    Control<TextBlock>("ConnectionText").Text=fresh?"● 本地服务已连接 · 每 "+interval.TotalSeconds+" 秒更新":"● 已连接 · 等待新硬件采样";
    Control<TextBlock>("GpuMemory").Text=GiB(Get(gpu,"used_bytes"))+" / "+GiB(Get(gpu,"total_bytes"))+" GiB";
    Control<TextBlock>("GpuTemperature").Text=Num(Get(gpu,"temperature")).HasValue?Str(Get(gpu,"temperature"))+" °C":"— °C";
    Control<TextBlock>("GpuDetail").Text="GPU "+Percent(Get(gpu,"utilization"))+"   ·   空闲 "+GiB(Get(gpu,"free_bytes"))+" GiB";
    Control<TextBlock>("GpuPerformance").Text="核心频率 "+(Num(Get(gpu,"clock_graphics_mhz")).HasValue?Str(Get(gpu,"clock_graphics_mhz"))+" MHz":"—")+"   ·   功耗 "+(Num(Get(gpu,"power_w")).HasValue?Str(Get(gpu,"power_w"))+" W":"—");
    SetBar("GpuBar",Get(gpu,"used_bytes"),Get(gpu,"total_bytes"));
    Control<TextBlock>("CpuValue").Text=Percent(Get(telemetry,"cpu_percent"));SetBar("CpuBar",Get(telemetry,"cpu_percent"),100d);
    Control<TextBlock>("CpuCaption").Text=Str(Get(hardware,"cores"))+" 核 · "+(Str(Get(hardware,"architecture")).Contains("ARM")?"ARM64":"CPU");
    Control<TextBlock>("RamValue").Text=GiB(Get(ram,"used_bytes"))+" GiB";Control<TextBlock>("RamCaption").Text="系统可见 "+GiB(Get(ram,"total_bytes"))+" GiB";SetBar("RamBar",Get(ram,"used_bytes"),Get(ram,"total_bytes"));
    Control<TextBlock>("ModelCount").Text=Items(Get(state,"models")).Count(m=>!Bool(Get(m,"missing")))+" 套";Control<TextBlock>("DiskValue").Text=GiB(Get(disk,"free_bytes"))+" GiB";
    Control<TextBlock>("TimeText").Text=Clock(Get(telemetry,"ts"));
    int pending=Items(Get(state,"jobs")).Count(j=>new[]{"queued","running","waiting"}.Contains(Str(Get(j,"state"))));
    int online=Dict(Get(state,"backends")).Values.Count(b=>Bool(Get(b,"online")));
    var errors=Items(Get(telemetry,"errors"));
    string status=errors.Length>0?"采样提示："+Str(errors[0]):online+" 个后端在线 · "+pending+" 个活动任务";
    Control<TextBlock>("FooterText").Text=DateTime.Now<toastUntil?toast:status;Control<TextBlock>("FooterText").ToolTip=Control<TextBlock>("FooterText").Text;
    double? used=Num(Get(gpu,"used_bytes")),total=Num(Get(gpu,"total_bytes"));
    if(timestamp.HasValue && timestamp.Value>0 && (points.Count==0 || timestamp.Value>points[points.Count-1].Item1)) {
     points.Add(Tuple.Create(timestamp.Value,fresh&&used.HasValue&&total.HasValue&&total>0?used/total*100:null,fresh?Num(Get(telemetry,"cpu_percent")):null,fresh?Num(Get(gpu,"utilization")):null,fresh?Num(Get(gpu,"power_w")):null));
     if(points.Count>60)points.RemoveAt(0);
    }
    DrawHistory();
    if(active=="models")RenderModels();else if(active=="backends")RenderBackends();else if(active=="jobs")RenderJobs();else if(active=="settings"&&!settingsDirty)FillSettings();
    if(diagnostic) {
     File.WriteAllText(Path.Combine(root,"data","desktop-diagnostic.json"),json.Serialize(new{ready=true,workspace=root,port=port,process=Process.GetCurrentProcess().Id,payload=PayloadInfo.Version,owned_server=ownedServer!=null,visible=Window.IsVisible,topmost=Window.Topmost,opacity=Window.Opacity,page=active}),Encoding.UTF8);
     if(Window.IsVisible && Window.ActualWidth>0) {
      var bitmap=new RenderTargetBitmap((int)Window.ActualWidth,(int)Window.ActualHeight,96,96,PixelFormats.Pbgra32);bitmap.Render(Window);var encoder=new PngBitmapEncoder();encoder.Frames.Add(BitmapFrame.Create(bitmap));using(var file=File.Create(Path.Combine(root,"data","desktop-card.png")))encoder.Save(file);
     }
    }
   }catch(Exception e){Control<TextBlock>("ConnectionText").Text="○ 服务未连接 · 显示上次采样";Report(e);}
   finally{polling=false;}
  }
  void SetBar(string name,object used,object total){var u=Num(used);var t=Num(total);Control<ProgressBar>(name).Value=u.HasValue&&t.HasValue&&t>0?Math.Max(0,Math.Min(100,u.Value/t.Value*100)):0;}
  void DrawHistory() {
   if(active!="overview"||!Window.IsVisible)return;
   if(points.Count==0)return;
   DrawHistoryGrid("HistoryCanvas",100);
   DrawSeries("HistoryCanvas","GpuHistoryLine",p=>p.Item2,100);
   DrawSeries("HistoryCanvas","GpuUtilizationHistoryLine",p=>p.Item4,100);
   DrawMetricHistory("PowerHistoryCanvas","PowerHistoryLine","PowerHistoryScale",p=>p.Item5,10,"W");
   Control<TextBlock>("HistoryTimeRange").Text=Clock(points[0].Item1)+" — "+Clock(points[points.Count-1].Item1)+" · 最近 "+points.Count+" 次采样";
  }
  void DrawMetricHistory(string canvas,string path,string label,Func<Tuple<double,double?,double?,double?,double?>,double?> value,double step,string unit) {
   var values=points.Select(value).Where(v=>v.HasValue).Select(v=>v.Value).ToArray();
   double top=values.Length==0?step:Math.Max(step,Math.Ceiling(values.Max()/step)*step);
   Control<TextBlock>(label).Text=values.Length==0?"暂无读数":"0–"+top.ToString("0",CultureInfo.InvariantCulture)+" "+unit;
   DrawHistoryGrid(canvas,top);
   DrawSeries(canvas,path,value,top);
  }
  void DrawHistoryGrid(string canvasName,double top) {
   var canvas=Control<Canvas>(canvasName);double left=34,right=Math.Max(left,canvas.ActualWidth-2),upper=5,lower=canvas.Height-5;
   var geometry=new StreamGeometry();
   using(var ctx=geometry.Open()) {
    for(int i=0;i<=4;i++){double y=upper+(lower-upper)*i/4;ctx.BeginFigure(new Point(left,y),false,false);ctx.LineTo(new Point(right,y),true,false);}
    for(int i=0;i<=10;i++){double x=left+(right-left)*i/10;ctx.BeginFigure(new Point(x,upper),false,false);ctx.LineTo(new Point(x,lower),true,false);}
   }
   geometry.Freeze();Control<System.Windows.Shapes.Path>(canvasName+"Grid").Data=geometry;
   string[] labels={"TopTick","MidTick","LowTick"};
   for(int i=0;i<3;i++) {
    var label=Control<TextBlock>(canvasName+labels[i]);label.Text=(top*(1-i/2d)).ToString("0.#",CultureInfo.InvariantCulture);
    Canvas.SetLeft(label,0);Canvas.SetTop(label,upper+(lower-upper)*i/2-5);
   }
  }
  void DrawSeries(string canvasName,string pathName,Func<Tuple<double,double?,double?,double?,double?>,double?> value,double top) {
   var canvas=Control<Canvas>(canvasName);double width=Math.Max(0,canvas.ActualWidth-36),height=canvas.Height;
   double start=points[0].Item1,end=points[points.Count-1].Item1;
   var geometry=new StreamGeometry();
   using(var ctx=geometry.Open()) {
    bool connected=false;double previous=0;
    foreach(var p in points) {
     var v=value(p);if(!v.HasValue){connected=false;continue;}
     var point=new Point(34+width*(p.Item1-start)/Math.Max(.001,end-start),height-5-Math.Max(0,Math.Min(top,v.Value))/top*(height-10));
     if(!connected || p.Item1-previous>timer.Interval.TotalSeconds*2.5)ctx.BeginFigure(point,false,false);else ctx.LineTo(point,true,false);
     connected=true;previous=p.Item1;
    }
   }
   geometry.Freeze();Control<System.Windows.Shapes.Path>(pathName).Data=geometry;
  }
  void ShowHistoryValue(object sender,MouseEventArgs e) {
   if(points.Count==0)return;var canvas=(Canvas)sender;
   double fraction=Math.Max(0,Math.Min(1,(e.GetPosition(canvas).X-34)/Math.Max(1,canvas.ActualWidth-36)));
   double ts=points[0].Item1+fraction*(points[points.Count-1].Item1-points[0].Item1);
   var p=points.OrderBy(v=>Math.Abs(v.Item1-ts)).First();
   canvas.ToolTip=Clock(p.Item1)+"\n专用显存占用率 "+(p.Item2.HasValue?p.Item2.Value.ToString("0",CultureInfo.InvariantCulture)+"%":"—")+"\nGPU 利用率 "+(p.Item4.HasValue?p.Item4.Value.ToString("0",CultureInfo.InvariantCulture)+"%":"—")+"\n功耗 "+(p.Item5.HasValue?p.Item5.Value.ToString("0.00",CultureInfo.InvariantCulture)+" W":"—");
  }
  void SelectPage(string page) {
   active=page;foreach(var p in panels)p.Value.Visibility=p.Key==page?Visibility.Visible:Visibility.Collapsed;
   foreach(var t in tabs){t.Value.Background=t.Key==page?new SolidColorBrush(Color.FromRgb(50,91,77)):Brushes.Transparent;t.Value.Foreground=t.Key==page?teal:muted;}
   if(state==null)return;
   if(page=="overview")DrawHistory();
   if(page=="models")RenderModels();if(page=="backends")RenderBackends();if(page=="jobs")RenderJobs();if(page=="settings")FillSettings();
  }
  TextBlock Text(string content,double size,Brush color=null) {return new TextBlock { Text=content,FontSize=size,Foreground=color??Window.Foreground,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,0,0,7) };}
  Border Card(StackPanel content) {return new Border { Child=content,Background=surface,CornerRadius=new CornerRadius(10),Padding=new Thickness(13),Margin=new Thickness(0,0,0,9) };}
  Button Button(string label,Action action) {var b=new Button { Content=label,Margin=new Thickness(0,5,7,0),Padding=new Thickness(10,6,10,6) };b.Click+=(s,e)=>action();return b;}
  Button BackendButton(string key,string command,string label,Action action) {var b=Button(label,action);System.Windows.Automation.AutomationProperties.SetAutomationId(b,key+"-"+command);return b;}
  async Task Job(string kind,object payload) {try{await Api("/api/jobs",new{kind=kind,payload=payload});Notify("任务已加入队列");await Poll();}catch(Exception e){Report(e);} }
  void RenderModels() {
   if(state==null)return;var panel=Control<StackPanel>("ModelList");string query=Control<TextBox>("ModelSearch").Text.Trim();
   var all=Items(Get(state,"models"));var categories=Items(Get(state,"model_categories"));string renderKey=modelCategory+"|"+query+json.Serialize(all)+json.Serialize(categories)+json.Serialize(Get(Get(state,"settings"),"profiles"));if(renderKey==modelRenderKey)return;modelRenderKey=renderKey;panel.Children.Clear();
   var matches=all.Where(m=>(modelCategory==""||Str(Get(m,"directory_category"))==modelCategory)&&(Str(Get(m,"name"))+" "+Str(Get(m,"path"))+" "+Str(Get(m,"format"))+" "+json.Serialize(Get(m,"components"))).IndexOf(query,StringComparison.OrdinalIgnoreCase)>=0).ToArray();
   var actions=new WrapPanel();actions.Children.Add(Button("扫描目录",async()=>await Job("scan",new{})));actions.Children.Add(Button("打开目录",OpenFolder));panel.Children.Add(actions);
   var summary=Text(all.Count(m=>!Bool(Get(m,"missing")))+" 套模型 · 包含 "+all.Where(m=>!Bool(Get(m,"missing"))).Sum(m=>Items(Get(m,"components")).Length)+" 个组件",12,muted);System.Windows.Automation.AutomationProperties.SetAutomationId(summary,"ModelSummary");panel.Children.Add(summary);
   var filters=new WrapPanel {Margin=new Thickness(0,0,0,12)};filters.Children.Add(CategoryButton("","全部 · "+all.Length,"shared"));
   foreach(var category in categories){string key=Str(Get(category,"id"));if(key=="unknown"&&Num(Get(category,"count"))==0)continue;filters.Children.Add(CategoryButton(key,TypeName(key)+" · "+Str(Get(category,"count")),Str(Get(category,"path"))));}panel.Children.Add(filters);
   if(matches.Length==0){var empty=new StackPanel { Margin=new Thickness(0,15,0,0) };empty.Children.Add(Text(query==""&&modelCategory!=""?"此分类暂无模型":"没有匹配的模型",16));var category=categories.FirstOrDefault(c=>Str(Get(c,"id"))==modelCategory);string directory=Str(Get(category,"path"));empty.Children.Add(Text(directory!=""?"安装目录："+Path.Combine(root,directory.Replace('/',Path.DirectorySeparatorChar)):"将手动下载的模型放入 shared 分类目录，随后扫描。",12,muted));panel.Children.Add(Card(empty));return;}
   foreach(var category in categories){string key=Str(Get(category,"id"));var group=matches.Where(m=>Str(Get(m,"directory_category"))==key).ToArray();if(group.Length==0)continue;var title=Text(Str(Get(category,"name"))+" · "+group.Length+" 套模型",15,teal);System.Windows.Automation.AutomationProperties.SetAutomationId(title,"category-heading-"+key);panel.Children.Add(title);panel.Children.Add(Text(Str(Get(category,"path")),10,muted));
   foreach(var model in group){var m=model;string id=Str(Get(m,"id"));var block=new StackPanel();block.Children.Add(Text(Str(Get(m,"name")),16));block.Children.Add(Text(TypeName(Str(Get(m,"directory_category")))+" · "+Str(Get(m,"format"))+" · "+Str(Get(m,"quantization"))+" · "+FileSize(Get(m,"bytes")),11,muted));
    var components=Items(Get(m,"components"));bool suite=components.Length>0;
    block.Children.Add(Text(Bool(Get(m,"missing"))?"文件缺失":Bool(Get(m,"complete"))?(suite?"组件齐全 · 已索引":"已索引"):(suite?"组件缺失":"分片缺失"),10,Bool(Get(m,"complete"))&&!Bool(Get(m,"missing"))?teal:Brushes.Salmon));
    var runtime=Get(m,"runtime");var status=Text(Str(Get(runtime,"label")),12,Str(Get(runtime,"state"))=="running"?teal:muted);System.Windows.Automation.AutomationProperties.SetAutomationId(status,"model-status-"+id);block.Children.Add(status);
    if(new[]{"xinference","vllm"}.Contains(Str(Get(runtime,"backend")))) {
     block.Children.Add(Text("API："+Str(Get(Get(Get(Get(state,"settings"),"backends"),Str(Get(runtime,"backend"))),"endpoint"))+"/v1",11,muted));
     string modelUid=Str(Get(Get(Get(Get(state,"settings"),"profiles"),id),"uid"));
     var uidRow=new DockPanel {Margin=new Thickness(0,3,0,8)};
     var copyUid=Button("复制 UID",()=>{try{System.Windows.Clipboard.SetText(modelUid);Notify("模型 UID 已复制");}catch(Exception e){Report(e);}});copyUid.IsEnabled=!string.IsNullOrWhiteSpace(modelUid);copyUid.ToolTip="复制 API 请求的 model 值";System.Windows.Automation.AutomationProperties.SetAutomationId(copyUid,"model-copy-uid-"+id);DockPanel.SetDock(copyUid,Dock.Right);uidRow.Children.Add(copyUid);
     var uidText=Text("模型 UID："+(string.IsNullOrWhiteSpace(modelUid)?"未配置":modelUid),11,muted);uidText.VerticalAlignment=VerticalAlignment.Center;System.Windows.Automation.AutomationProperties.SetAutomationId(uidText,"model-uid-"+id);uidRow.Children.Add(uidText);block.Children.Add(uidRow);
    }
    if(Str(Get(runtime,"error"))!="")block.Children.Add(Text(Str(Get(runtime,"error")),10,Brushes.Salmon));
    bool voice=Str(Get(m,"backend"))=="qwen_tts_gui";
    if(voice)block.Children.Add(VoiceButton(m));
    else {var controls=new WrapPanel();var start=Button(Bool(Get(runtime,"needs_profile"))?"配置启动":"启动模型",async()=>{if(Bool(Get(runtime,"needs_profile")))ModelDialog(m);else await Job("model_start",new{model_id=id});});start.IsEnabled=Bool(Get(runtime,"can_start"));System.Windows.Automation.AutomationProperties.SetAutomationId(start,"model-start-"+id);controls.Children.Add(start);
    var stop=Button("停止模型",async()=>await Job("model_stop",new{model_id=id}));stop.IsEnabled=Bool(Get(runtime,"can_stop"));System.Windows.Automation.AutomationProperties.SetAutomationId(stop,"model-stop-"+id);controls.Children.Add(stop);block.Children.Add(controls);}
    if(suite){var expander=new Expander {Header="包含 "+components.Length+" 个组件 · 展开查看",Foreground=muted,Margin=new Thickness(0,5,0,7),IsExpanded=expandedModels.Contains(id),Content=ComponentPanel(m)};System.Windows.Automation.AutomationProperties.SetAutomationId(expander,"components-"+id);expander.Expanded+=(s,e)=>expandedModels.Add(id);expander.Collapsed+=(s,e)=>expandedModels.Remove(id);block.Children.Add(expander);if(!voice)block.Children.Add(Button("打开 ComfyUI",OpenComfy));}
    else block.Children.Add(Text(Str(Get(m,"path")),10,muted));
    block.Children.Add(Button(suite?"套件详情":new[]{"llm","vision"}.Contains(Str(Get(m,"type")))?"启动参数":"管理模型",()=>ModelDialog(m)));var delete=Button("删除模型",()=>DeleteModelDialog(m));System.Windows.Automation.AutomationProperties.SetAutomationId(delete,"model-delete-"+id);block.Children.Add(delete);var card=Card(block);System.Windows.Automation.AutomationProperties.SetAutomationId(card,"model-"+id);panel.Children.Add(card);}
   }
  }
  Button VoiceButton(object m) {
   string id=Str(Get(m,"id"));
   var button=Button("打开语音界面",async()=>{try{await Api("/api/voice-design/open",new{model_id=id});}catch(Exception e){Report(e);}});
   button.IsEnabled=Bool(Get(m,"complete"))&&!Bool(Get(m,"missing"));
   System.Windows.Automation.AutomationProperties.SetAutomationId(button,"model-open-voice-"+id);
   return button;
  }
  Button CategoryButton(string key,string label,string directory){var button=Button(label,()=>{modelCategory=key;RenderModels();});button.Background=modelCategory==key?new SolidColorBrush(Color.FromRgb(50,91,77)):surface;button.Foreground=modelCategory==key?teal:muted;button.ToolTip=directory;System.Windows.Automation.AutomationProperties.SetAutomationId(button,"model-category-"+(key==""?"all":key));return button;}
  void OpenComfy(){try{Process.Start(new ProcessStartInfo(Str(Get(Get(Get(Get(state,"settings"),"backends"),"comfyui"),"endpoint"))){UseShellExecute=true});}catch(Exception e){Report(e);}}
  StackPanel ComponentPanel(object model){var panel=new StackPanel {Margin=new Thickness(6,10,0,0)};foreach(var c in Items(Get(model,"components"))){bool missing=Bool(Get(c,"missing"))||Bool(Get(model,"missing"));var item=new StackPanel {Margin=new Thickness(0,0,0,9)};item.Children.Add(Text(Str(Get(c,"role"))+" · "+(missing?"文件缺失":FileSize(Get(c,"bytes"))),11,missing?Brushes.Salmon:teal));item.Children.Add(Text(Str(Get(c,"name")),11));item.Children.Add(Text(Path.Combine(root,Str(Get(c,"path"))),10,muted));panel.Children.Add(item);}return panel;}
  void RenderBackends() {
   var panel=Control<StackPanel>("BackendList");panel.Children.Clear();panel.Children.Add(Button("检查连接",async()=>await Job("probe",new{})));
   foreach(var entry in Dict(Get(state,"backends"))) {
    string key=entry.Key;object b=entry.Value,service=Get(b,"service");
    string endpoint=Str(Get(Get(Get(Get(state,"settings"),"backends"),key),"endpoint"));
    var block=new StackPanel();block.Children.Add(Text(key=="vllm"?"vLLM · 默认 LLM":key=="xinference"?"Xinference · 统一管理":"ComfyUI",16));
    block.Children.Add(Text(Bool(Get(b,"online"))?"● 已连接":"○ 未连接",11,Bool(Get(b,"online"))?teal:Brushes.SandyBrown));
    block.Children.Add(Text(endpoint,11,muted));block.Children.Add(Text(Str(Get(b,"message")),11,muted));
    if(Bool(Get(service,"installed"))) block.Children.Add(Text("版本 "+Str(Get(service,"version"))+" · "+(Bool(Get(service,"managed"))?"本机进程运行中":"已安装"),11,muted));
    if(key=="comfyui"&&Bool(Get(b,"online")))block.Children.Add(Text("运行 "+Str(Get(b,"running"))+" · 排队 "+Str(Get(b,"pending")),12));
    var actions=new WrapPanel();
    if(key!="vllm"&&Bool(Get(service,"installed"))&&!Bool(Get(b,"online")))actions.Children.Add(BackendButton(key,"start","启动",async()=>await Job("backend_start",new{backend=key})));
    if(key!="vllm"&&Bool(Get(service,"managed")))actions.Children.Add(BackendButton(key,"stop","停止",async()=>await Job("backend_stop",new{backend=key})));
    if(Bool(Get(b,"online")))actions.Children.Add(BackendButton(key,"open","打开界面",()=>Process.Start(new ProcessStartInfo(endpoint){UseShellExecute=true})));
    if(Bool(Get(service,"installed")))actions.Children.Add(Button("查看日志",()=>{string path=Str(Get(service,"log"));if(File.Exists(path))Process.Start(new ProcessStartInfo("notepad.exe","\""+path+"\""){UseShellExecute=true});}));
    if(key=="xinference"&&File.Exists(Path.Combine(root,"configs","private","xinference-login.json")))actions.Children.Add(Button("登录信息",()=>Process.Start(new ProcessStartInfo("notepad.exe","\""+Path.Combine(root,"configs","private","xinference-login.json")+"\""){UseShellExecute=true})));
    block.Children.Add(actions);panel.Children.Add(Card(block));
   }
   panel.Children.Add(Text("Xinference 已加载模型",13));
   var running=Items(Get(Get(Get(state,"backends"),"xinference"),"models"));
   if(running.Length==0)panel.Children.Add(Text("暂无运行模型",12,muted));
   foreach(var item in running){string uid=Str(Get(item,"id"));var block=new StackPanel();block.Children.Add(Text(uid,12));block.Children.Add(Button("卸载",async()=>await Job("unload",new{uid=uid})));panel.Children.Add(Card(block));}
  }
  readonly HashSet<string> expandedJobs=new HashSet<string>();
  readonly Dictionary<string,Tuple<string,Border>> jobCards=new Dictionary<string,Tuple<string,Border>>();
  void AddJobHistory(StackPanel block,object job,string id) {
   if(!new[]{"load","model_start","model_stop"}.Contains(Str(Get(job,"kind"))))return;
   var steps=Items(Get(job,"steps"));
   Func<StackPanel> createBody=()=>{
   var body=new StackPanel();
   body.Children.Add(Text(Clock(Get(job,"created"))+"  已加入队列",11,muted));
   foreach(var step in steps)body.Children.Add(Text(Clock(Get(step,"ts"))+"  "+Str(Get(step,"label")),12));
   if(steps.Length==0) {
    body.Children.Add(Text("此记录暂无阶段时间",11,muted));
    var result=Get(job,"result");
    if(Bool(Get(result,"verified_in_model_list")))body.Children.Add(Text("任务结果：已核对后端模型列表",12));
    if(Get(result,"load_seconds")!=null)body.Children.Add(Text("任务结果：加载 "+Str(Get(result,"load_seconds"))+" 秒 · Worker "+Str(Get(result,"worker")),12));
   }
   return body;
   };
   var section=new Expander {Foreground=Window.Foreground,Header="阶段与校验（"+steps.Length+"）",IsExpanded=expandedJobs.Contains(id)};
   if(section.IsExpanded)section.Content=createBody();
   section.Expanded+=(sender,e)=>{expandedJobs.Add(id);if(section.Content==null)section.Content=createBody();};
   section.Collapsed+=(sender,e)=>expandedJobs.Remove(id);
   block.Children.Add(section);
  }
  async Task ClearJobs() {
   if(MessageBox.Show(Window,"清空全部已结束任务及其阶段记录？排队、等待和运行中的任务会保留。","清空记录",MessageBoxButton.YesNo,MessageBoxImage.Question)!=MessageBoxResult.Yes)return;
   var button=Control<Button>("ClearJobsButton");button.IsEnabled=false;
   try{var result=await Api("/api/jobs/clear",new{});Notify("已清理 "+Str(Get(result,"deleted"))+" 条任务记录");await Poll();}catch(Exception e){Report(e);}finally{button.IsEnabled=true;}
  }
  void RenderJobs() {
   var panel=Control<StackPanel>("JobList");var jobs=Items(Get(state,"jobs"));
   var ids=new HashSet<string>(jobs.Select(j=>Str(Get(j,"id"))));
   foreach(var old in jobCards.Keys.Where(id=>!ids.Contains(id)).ToArray()){panel.Children.Remove(jobCards[old].Item2);jobCards.Remove(old);expandedJobs.Remove(old);}
   if(jobs.Length==0){if(panel.Children.Count==0)panel.Children.Add(Text("暂无任务记录",13,muted));return;}
   if(jobCards.Count==0)panel.Children.Clear();
   int index=0;
   foreach(var item in jobs){var j=item;string id=Str(Get(j,"id")),status=Str(Get(j,"state"));
   string key=json.Serialize(j);Tuple<string,Border> cached;
   if(jobCards.TryGetValue(id,out cached)&&cached.Item1==key){
    if(panel.Children.IndexOf(cached.Item2)!=index){panel.Children.Remove(cached.Item2);panel.Children.Insert(index,cached.Item2);}index++;continue;
   }
   if(cached!=null)panel.Children.Remove(cached.Item2);
   var block=new StackPanel();block.Children.Add(Text(JobName(Str(Get(j,"kind")))+"  ·  "+JobState(status),13));block.Children.Add(Text(Clock(Get(j,"updated"))+"  "+Str(Get(j,"message")),11,status=="failed"?Brushes.Salmon:muted));if(status=="running"||status=="waiting"||status=="queued"||status=="succeeded"){
    var percent=Num(Get(j,"percent"));
    var progress=new ProgressBar {Height=5,Margin=new Thickness(0,4,0,4),IsIndeterminate=(status=="running"||status=="waiting")&&!percent.HasValue,Value=status=="succeeded"?100:(percent??0)};
    block.Children.Add(progress);
   }
   AddJobHistory(block,j,id);
   var actions=new WrapPanel();actions.Children.Add(Button("详情",()=>DetailDialog("任务详情",json.Serialize(j))));if(status=="queued"||status=="waiting")actions.Children.Add(Button("取消",async()=>{try{await Api("/api/jobs/cancel",new{id=id});await Poll();}catch(Exception e){Report(e);}}));block.Children.Add(actions);var card=Card(block);jobCards[id]=Tuple.Create(key,card);panel.Children.Insert(index++,card);}
  }
  void FillSettings() {
   object s=Get(state,"settings"),backends=Get(s,"backends"),x=Get(backends,"xinference"),c=Get(backends,"comfyui");
   Control<ComboBox>("RefreshIntervalInput").SelectedValue=Str(Get(s,"refresh_seconds")??1);
   Control<TextBlock>("RootText").Text=root;Control<TextBox>("ReserveInput").Text=Str(Get(s,"reserve_gpu_gib"));Control<TextBox>("SystemReserveInput").Text=Str(Get(s,"reserve_system_gib"));Control<TextBox>("XinferenceInput").Text=Str(Get(x,"endpoint"));Control<TextBox>("ComfyInput").Text=Str(Get(c,"endpoint"));Control<CheckBox>("XinferenceEnabled").IsChecked=Bool(Get(x,"enabled"));Control<CheckBox>("ComfyEnabled").IsChecked=Bool(Get(c,"enabled"));settingsDirty=false;
  }
  async Task SaveSettings() {
   try {double reserve;if(!double.TryParse(Control<TextBox>("ReserveInput").Text,NumberStyles.Float,CultureInfo.InvariantCulture,out reserve))throw new Exception("请输入有效的预留 GiB 数值。");
    double systemReserve;if(!double.TryParse(Control<TextBox>("SystemReserveInput").Text,NumberStyles.Float,CultureInfo.InvariantCulture,out systemReserve))throw new Exception("请输入有效的系统预留 GiB 数值。");
    int refreshSeconds=int.Parse((string)Control<ComboBox>("RefreshIntervalInput").SelectedValue,CultureInfo.InvariantCulture);
    await Api("/api/settings",new{refresh_seconds=refreshSeconds,reserve_gpu_gib=reserve,reserve_system_gib=systemReserve,backends=new{xinference=new{endpoint=Control<TextBox>("XinferenceInput").Text,enabled=Control<CheckBox>("XinferenceEnabled").IsChecked==true},comfyui=new{endpoint=Control<TextBox>("ComfyInput").Text,enabled=Control<CheckBox>("ComfyEnabled").IsChecked==true}}});settingsDirty=false;Notify("设置已保存");await Poll();
   }catch(Exception e){Report(e);}
  }
  Window Dialog(string title,FrameworkElement body,int width=560,int height=570) {
   return new Window { Title=title,Owner=Window,Content=body,Width=width,Height=height,MaxHeight=Math.Max(450,SystemParameters.WorkArea.Height-50),Background=background,Foreground=Window.Foreground,FontFamily=Window.FontFamily,FontSize=12,WindowStartupLocation=WindowStartupLocation.CenterScreen,Resources=Window.Resources,Icon=Window.Icon };
  }
  void DetailDialog(string title,string content) {var box=new TextBox {Text=content,IsReadOnly=true,TextWrapping=TextWrapping.Wrap,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,Margin=new Thickness(15)};Dialog(title,box).ShowDialog();}
  void DeleteModelDialog(object model) {
   string id=Str(Get(model,"id"));var body=new StackPanel {Margin=new Thickness(20)};
   var dialog=Dialog("确认删除模型",new ScrollViewer {Content=body,VerticalScrollBarVisibility=ScrollBarVisibility.Auto},620,580);
   bool closed=false,requested=false;dialog.Closed+=(s,e)=>closed=true;
   body.Children.Add(Text(Str(Get(model,"name")),18));
   var status=Text("正在检查后端状态和模型文件，请稍候…",12);System.Windows.Automation.AutomationProperties.SetAutomationId(status,"DeleteModelStatus");body.Children.Add(status);
   var close=Button("取消",()=>dialog.Close());close.IsCancel=true;body.Children.Add(close);
   dialog.ContentRendered+=async(sender,args)=>{
    if(requested)return;requested=true;
    try {
     var plan=await Api("/api/models/delete-preview",new{model_id=id});
     if(closed)return;
     string name=Str(Get(plan,"name"));body.Children.Clear();
    body.Children.Add(Text("永久删除模型",20));body.Children.Add(Text(name,15));
    body.Children.Add(Text("将删除 "+Items(Get(plan,"files")).Length+" 个文件，约 "+FileSize(Get(plan,"bytes"))+"，并移除启动配置。文件不进入回收站。",12));
    body.Children.Add(Text(Str(Get(plan,"path")),11,muted));
    var paths=Items(Get(plan,"files")).Select(f=>Str(Get(f,"path"))).ToArray();
    body.Children.Add(new TextBox {Text=string.Join("\n",paths),IsReadOnly=true,Height=130,TextWrapping=TextWrapping.Wrap,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,Margin=new Thickness(0,10,0,10)});
    var retained=Items(Get(plan,"retained"));
    if(retained.Length>0)body.Children.Add(Text("以下共用组件将保留：\n"+string.Join("\n",retained.Select(Str)),11,muted));
    body.Children.Add(Text("请输入完整模型名称以确认：",12));var input=new TextBox {Margin=new Thickness(0,8,0,8)};
    System.Windows.Automation.AutomationProperties.SetAutomationId(input,"DeleteModelName");body.Children.Add(input);
    var feedback=Text("",12);body.Children.Add(feedback);var actions=new WrapPanel();body.Children.Add(actions);
    var cancel=Button("取消",()=>dialog.Close());cancel.IsCancel=true;actions.Children.Add(cancel);
    bool deleting=false;Button confirm=null;confirm=Button("永久删除",async()=>{if(deleting)return;deleting=true;confirm.IsEnabled=false;cancel.IsEnabled=false;input.IsEnabled=false;try{await Api("/api/models/delete",new{model_id=id,confirmation_name=input.Text,confirmation_token=Str(Get(plan,"confirmation_token"))});dialog.Close();Notify("模型已删除");await Poll();}catch(Exception e){feedback.Text=e.Message;}finally{deleting=false;cancel.IsEnabled=true;input.IsEnabled=true;confirm.IsEnabled=input.Text==name;}});
    confirm.IsEnabled=false;confirm.Background=new SolidColorBrush(Color.FromRgb(118,45,45));
    System.Windows.Automation.AutomationProperties.SetAutomationId(confirm,"DeleteModelConfirm");
    input.TextChanged+=(s,e)=>confirm.IsEnabled=!deleting&&input.Text==name;actions.Children.Add(confirm);
    }catch(Exception e){
     Log(e.ToString());if(closed)return;
     status.Text="暂时无法删除："+e.Message;close.Content="关闭";
    }
   };
   dialog.ShowDialog();
  }
  void ModelDialog(object model) {
   if(diagnostic)Log("Opening model configuration dialog");
   string id=Str(Get(model,"id"));object profile=Get(Get(Get(state,"settings"),"profiles"),id);var body=new StackPanel { Margin=new Thickness(20) };
   if(Str(Get(model,"backend"))!="comfyui"&&((profile==null&&new[]{"llm","vision"}.Contains(Str(Get(model,"type"))))||Str(Get(Get(profile,"parameters"),"model_type"))=="LLM")){LLMLaunchDialog(model,profile);return;}
   body.Children.Add(Text(Str(Get(model,"name")),18));body.Children.Add(Text(Path.Combine(root,Str(Get(model,"path"))),11,muted));
   var info=new WrapPanel();info.Children.Add(Button("计算 SHA-256",async()=>await Job("hash",new{model_id=id})));info.Children.Add(Button("文件信息",()=>DetailDialog("模型文件",json.Serialize(model))));body.Children.Add(info);
   if(Str(Get(model,"backend"))=="qwen_tts_gui"){body.Children.Add(ComponentPanel(model));body.Children.Add(VoiceButton(model));Dialog("模型套件",new ScrollViewer {Content=body},600,650).ShowDialog();return;}
   if(Str(Get(model,"backend"))=="comfyui"){body.Children.Add(ComponentPanel(model));body.Children.Add(Text("在 ComfyUI 工作流中选择对应组件。已索引表示文件存在，尚未验证推理。",11,muted));body.Children.Add(Button("打开 ComfyUI",OpenComfy));Dialog("模型套件",new ScrollViewer {Content=body,VerticalScrollBarVisibility=ScrollBarVisibility.Auto},600,650).ShowDialog();return;}
   body.Children.Add(Text("Xinference 本地启动配置",14));body.Children.Add(Text("模型 UID",11,muted));
   var uid=new TextBox {Text=profile==null?"local-"+id.Substring(0,8):Str(Get(profile,"uid")),Margin=new Thickness(0,0,0,12)};body.Children.Add(uid);
   body.Children.Add(Text("自动 GPU 预算（GiB，保存时重新计算）",11,muted));var budget=new TextBox {IsReadOnly=true,Text=profile==null?Math.Ceiling((Num(Get(model,"bytes"))??0)/1073741824d*1.2+4).ToString(CultureInfo.InvariantCulture):Str(Get(profile,"estimated_gpu_gib")),Margin=new Thickness(0,0,0,12)};body.Children.Add(budget);
   body.Children.Add(Text("启动参数 JSON · 路径由本地索引传入",11,muted));var args=new TextBox {Text=profile==null?"{\n  \"model_name\": \"\",\n  \"model_type\": \"LLM\",\n  \"model_engine\": \"llama.cpp\",\n  \"model_format\": \"ggufv2\"\n}":json.Serialize(Get(profile,"parameters")),AcceptsReturn=true,Height=170,FontFamily=new FontFamily("Consolas"),VerticalScrollBarVisibility=ScrollBarVisibility.Auto,TextWrapping=TextWrapping.Wrap};body.Children.Add(args);
   var feedback=Text("",11,teal);var actions=new WrapPanel();
   actions.Children.Add(Button("保存配置",async()=>{try{double n;if(!double.TryParse(budget.Text,NumberStyles.Float,CultureInfo.InvariantCulture,out n))throw new Exception("GPU 预算必须是数字");await Api("/api/profile",new{model_id=id,uid=uid.Text,estimated_gpu_gib=n,parameters=json.DeserializeObject(args.Text)});feedback.Text="配置已保存";await Poll();}catch(Exception e){feedback.Text=e.Message;}}));
   actions.Children.Add(Button("加载已保存配置",async()=>{try{await Api("/api/jobs",new{kind="load",payload=new{model_id=id}});feedback.Text="加载任务已加入队列";await Poll();}catch(Exception e){feedback.Text=e.Message;}}));body.Children.Add(actions);body.Children.Add(feedback);
   Dialog("管理模型",new ScrollViewer {Content=body,VerticalScrollBarVisibility=ScrollBarVisibility.Auto},600,650).ShowDialog();
  }
  string PrettyJson(object value,int depth=0) {
   string pad=new string(' ',depth*2),inner=pad+"  ";
   if(value is Dictionary<string,object>){var values=Dict(value);return values.Count==0?"{}":"{\n"+string.Join(",\n",values.Select(kv=>inner+json.Serialize(kv.Key)+": "+PrettyJson(kv.Value,depth+1)))+"\n"+pad+"}";}
   if(value is object[]||value is ArrayList)return "["+string.Join(", ",Items(value).Select(v=>PrettyJson(v,depth+1)))+"]";
   return json.Serialize(value);
  }
  object ParseLaunchField(object field,string raw) {
   string key=Str(Get(field,"key")),kind=Str(Get(field,"kind"));
   if(kind=="string")return raw;
   if(raw=="null")return null;
   if(kind=="gpu"&&raw=="auto")return raw;
   if(kind=="json"||kind=="gpu"||kind=="bool")return json.DeserializeObject(raw);
   if(kind=="size"&&raw.Contains("_"))return raw;
   if(kind=="int"){long n;if(!long.TryParse(raw,NumberStyles.Integer,CultureInfo.InvariantCulture,out n))throw new Exception(key+" 必须是整数");return n;}
   double value;if(!double.TryParse(raw,NumberStyles.Float,CultureInfo.InvariantCulture,out value)||double.IsNaN(value)||double.IsInfinity(value))throw new Exception(key+" 必须是有效数值");return value;
  }
  void LLMLaunchDialog(object model,object profile) {
   string id=Str(Get(model,"id"));var fields=Items(Get(Get(state,"launch_schema"),"fields"));
   var parameters=profile==null?new Dictionary<string,object>{{"model_type","LLM"},{"model_name",""},{"model_engine","vLLM"},{"model_format","pytorch"},{"context_length",4096},{"kv_cache_gib",1},{"request_limits",2}}:Dict(Get(profile,"parameters"));
   var body=new StackPanel {Margin=new Thickness(20)};
   body.Children.Add(Text(Str(Get(model,"name"))+" · LLM 启动配置",18));body.Children.Add(Text(Path.Combine(root,Str(Get(model,"path"))),11,muted));
   var fileActions=new WrapPanel();fileActions.Children.Add(Button("文件信息",()=>DetailDialog("模型文件",PrettyJson(model))));fileActions.Children.Add(Button("计算 SHA-256",async()=>await Job("hash",new{model_id=id})));body.Children.Add(fileActions);
   body.Children.Add(Text(Str(Get(Get(state,"launch_schema"),"note")),11,muted));
   body.Children.Add(Text("模型 UID",11));var uid=new TextBox {Text=profile==null?"local-"+id.Substring(0,8):Str(Get(profile,"uid")),Margin=new Thickness(0,0,0,12)};System.Windows.Automation.AutomationProperties.SetAutomationId(uid,"LaunchUid");body.Children.Add(uid);
   body.Children.Add(Text("自动 GPU 预算（GiB；改参数后点计算预算，保存和启动时重算）",11));var budget=new TextBox {IsReadOnly=true,Text=profile==null?Math.Ceiling((Num(Get(model,"bytes"))??0)/1073741824d*1.2+4).ToString(CultureInfo.InvariantCulture):Str(Get(profile,"estimated_gpu_gib")),Margin=new Thickness(0,0,0,12)};System.Windows.Automation.AutomationProperties.SetAutomationId(budget,"LaunchBudget");body.Children.Add(budget);
   var readers=new Dictionary<string,Func<string>>();var wrappers=new Dictionary<string,FrameworkElement>();ComboBox engine=null;Expander engineSection=null;
   foreach(string group in fields.Select(f=>Str(Get(f,"group"))).Distinct()) {
    var grid=new Grid();grid.ColumnDefinitions.Add(new ColumnDefinition());grid.ColumnDefinitions.Add(new ColumnDefinition());int index=0;
    foreach(var field in fields.Where(f=>Str(Get(f,"group"))==group)) {
     string key=Str(Get(field,"key")),kind=Str(Get(field,"kind"));object initial;string value=parameters.TryGetValue(key,out initial)?(initial is string?(string)initial:json.Serialize(initial)):(Get(field,"default")==null?"":json.Serialize(Get(field,"default")));
     if(key=="gpu_idx"&&Items(initial).Length==1)value=Str(Items(initial)[0]);
     var wrapper=new StackPanel {Margin=new Thickness(0,0,14,12)};wrapper.Children.Add(Text(Str(Get(field,"label")),12));wrapper.Children.Add(Text(key,10,muted));FrameworkElement input;
     if(kind=="bool") {
      var combo=new ComboBox {MinHeight=30,Foreground=Brushes.Black,SelectedValuePath="Tag"};
      string[] values={"","true","false"},labels={"后端默认（不传入）","启用","禁用"};for(int i=0;i<values.Length;i++)combo.Items.Add(new ComboBoxItem {Content=labels[i],Tag=values[i]});combo.SelectedValue=value;readers[key]=()=>Str(combo.SelectedValue);input=combo;
     } else if(Items(Get(field,"choices")).Length>0) {
      var combo=new ComboBox {IsEditable=false,MinHeight=30,Foreground=Brushes.Black,SelectedValuePath="Tag"};combo.Items.Add(new ComboBoxItem {Content="后端默认（不传入）",Tag=""});foreach(var choice in Items(Get(field,"choices")))combo.Items.Add(new ComboBoxItem {Content=Str(choice),Tag=Str(choice)});combo.SelectedValue=value;readers[key]=()=>Str(combo.SelectedValue);input=combo;if(key=="model_engine")engine=combo;
     } else {var box=new TextBox {Text=value};readers[key]=()=>box.Text;input=box;}
     System.Windows.Automation.AutomationProperties.SetAutomationId(input,"launch-"+key);input.ToolTip=Str(Get(field,"hint"))+((key=="n_batch"||key=="n_ubatch")?"":" 留空沿用后端默认。");wrapper.Children.Add(input);
     if(Str(Get(field,"hint"))!="")wrapper.Children.Add(Text(Str(Get(field,"hint")),10,muted));wrappers[key]=wrapper;
     if(index%2==0)grid.RowDefinitions.Add(new RowDefinition {Height=GridLength.Auto});Grid.SetRow(wrapper,index/2);Grid.SetColumn(wrapper,index%2);grid.Children.Add(wrapper);index++;
    }
    var section=new Expander {Header=group,Content=grid,IsExpanded=true,Margin=new Thickness(0,10,0,8),Foreground=Window.Foreground};body.Children.Add(section);if(group=="引擎参数")engineSection=section;
   }
   Action updateEngine=()=>{string selectedEngine=readers["model_engine"]().Trim(),name=readers["model_name"]().Trim();bool any=false;foreach(var f in fields){string key=Str(Get(f,"key"));var engines=Items(Get(f,"engines"));var models=Items(Get(f,"models"));bool visible=(engines.Length==0||engines.Any(e=>Str(e).Equals(selectedEngine,StringComparison.OrdinalIgnoreCase)))&&(models.Length==0||models.Any(m=>Str(m)==name));wrappers[key].Visibility=visible?Visibility.Visible:Visibility.Collapsed;if(engines.Length>0&&visible)any=true;}engineSection.Visibility=any?Visibility.Visible:Visibility.Collapsed;};
   engine.SelectionChanged+=(s,e)=>Window.Dispatcher.BeginInvoke(updateEngine);wrappers["model_name"].AddHandler(TextBox.TextChangedEvent,new TextChangedEventHandler((s,e)=>updateEngine()));updateEngine();
   var preview=new TextBox {IsReadOnly=true,AcceptsReturn=true,Height=220,FontFamily=new FontFamily("Consolas"),TextWrapping=TextWrapping.Wrap,VerticalScrollBarVisibility=ScrollBarVisibility.Auto};System.Windows.Automation.AutomationProperties.SetAutomationId(preview,"LaunchPreview");var previewSection=new Expander {Header="最终启动请求预览",Content=preview,Margin=new Thickness(0,15,0,0)};body.Children.Add(previewSection);
   Func<object> collect=()=>{
    var args=new Dictionary<string,object>(Dict(Get(Get(state,"launch_schema"),"fixed_parameters")));args["model_type"]="LLM";
    foreach(var f in fields){string key=Str(Get(f,"key"));if(wrappers[key].Visibility!=Visibility.Visible)continue;string raw=readers[key]().Trim();if(raw==""){if(Bool(Get(f,"required")))throw new Exception("请填写 "+key);continue;}args[key]=ParseLaunchField(f,raw);}
    double n;if(!double.TryParse(budget.Text,NumberStyles.Float,CultureInfo.InvariantCulture,out n)||double.IsNaN(n)||double.IsInfinity(n))throw new Exception("GPU 预算必须是有效数字");return new{model_id=id,uid=uid.Text.Trim(),estimated_gpu_gib=n,parameters=args};
   };
   var dock=new DockPanel();var bottom=new StackPanel {Margin=new Thickness(20,10,20,15)};var feedback=Text("只提交本机支持的字段；留空沿用后端默认。",11,muted);System.Windows.Automation.AutomationProperties.SetAutomationId(feedback,"LaunchFeedback");var actions=new WrapPanel();bottom.Children.Add(feedback);bottom.Children.Add(actions);DockPanel.SetDock(bottom,Dock.Bottom);dock.Children.Add(bottom);var scroll=new ScrollViewer {Content=body,VerticalScrollBarVisibility=ScrollBarVisibility.Auto};dock.Children.Add(scroll);
   Func<string,Task> perform=async(mode)=>{foreach(Button b in actions.Children)b.IsEnabled=false;try{object data=collect();if(mode=="estimate"){var v=await Api("/api/profile/estimate",data);budget.Text=Str(Get(v,"gpu_gib"));feedback.Text="GPU "+Str(Get(v,"gpu_gib"))+" GiB · 提交 "+Str(Get(v,"commit_gib"))+" GiB（未加预留）；权重 "+Str(Get(v,"weights_gib"))+" / 缓存 "+Str(Get(v,"cache_gib"))+" / 运行余量 "+Str(Get(v,"runtime_gib"))+" GiB";}else if(mode=="preview"){preview.Text=PrettyJson(await Api("/api/profile/preview",data));previewSection.IsExpanded=true;previewSection.BringIntoView();feedback.Text="校验通过；预览未保存、未启动模型。";}else{await Api("/api/profile",data);feedback.Text="配置已保存，下次启动生效。";if(mode=="start"){await Api("/api/jobs",new{kind="model_start",payload=new{model_id=id}});feedback.Text="配置已保存，启动任务已加入队列。";}await Poll();}}catch(Exception e){feedback.Text=e.Message;}finally{foreach(Button b in actions.Children)b.IsEnabled=true;}};
   actions.Children.Add(Button("计算预算",async()=>await perform("estimate")));
   var previewButton=Button("预览请求",async()=>await perform("preview"));System.Windows.Automation.AutomationProperties.SetAutomationId(previewButton,"LaunchPreviewButton");actions.Children.Add(previewButton);
   var save=Button("保存配置",async()=>await perform("save"));System.Windows.Automation.AutomationProperties.SetAutomationId(save,"LaunchSave");actions.Children.Add(save);
   var start=Button("保存并启动",async()=>await perform("start"));System.Windows.Automation.AutomationProperties.SetAutomationId(start,"LaunchSaveStart");actions.Children.Add(start);
   if(diagnostic)Log("LLM editor controls ready");
   var launchWindow=Dialog("LLM 详细启动参数",dock,790,800);
   if(profile!=null){var switchButton=Button("切换引擎（恢复已保存参数）",async()=>{try{await Api("/api/profile/engine",new{model_id=id,engine=Str(Get(Get(profile,"parameters"),"model_engine"))=="vLLM"?"Transformers":"vLLM"});await Poll();launchWindow.Close();ModelDialog(model);}catch(Exception e){feedback.Text=e.Message;}});System.Windows.Automation.AutomationProperties.SetAutomationId(switchButton,"LaunchSwitchEngine");actions.Children.Add(switchButton);}
   launchWindow.ShowDialog();
  }
  public async Task Quit() {
   if(quitting)return;quitting=true;timer.Stop();SaveWindow();
   // Cancel only tasks that have not dispatched model work. Loaded models and
   // running operations belong to independent backends and remain untouched.
   try {var result=await Api("/api/jobs/cancel-pending",new{});var busy=(Num(Get(result,"running"))??0)>0;if(!busy&&ownedServer!=null&&!ownedServer.HasExited)await Api("/api/shutdown",new{});else if(busy)Log("Desktop exited; running operations remain active.");}catch(Exception e){Log(e.Message);}
   Window.Close();
  }
 }
}
