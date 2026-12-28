using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;

namespace ModelDesk {
 public sealed partial class Desk {
  static bool english;
  static readonly Dictionary<string,string> translations=LoadTranslations();
  static readonly string[][] formats=translations.Where(pair=>pair.Key.Contains("{0}"))
   .Select(pair=>pair.Key.Split(new[]{"{0}"},StringSplitOptions.None).Concat(new[]{pair.Value}).ToArray()).ToArray();
  readonly List<Action> languageBindings=new List<Action>();

  static Dictionary<string,string> LoadTranslations() {
   using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("en.json"))
   using(var reader=new StreamReader(stream))
    return new JavaScriptSerializer().Deserialize<Dictionary<string,string>>(reader.ReadToEnd());
  }

  internal static string T(string source) {
   string value;
   return english && translations.TryGetValue(source,out value)?value:source;
  }

  // Only translate UI labels. Keep file names, user input and raw JSON intact.
  static string Message(string source) {
   if(!english || translations.ContainsKey(source))return T(source);
   foreach(var format in formats) {
    var length=source.Length-format[0].Length-format[1].Length;
    if(length>0 && source.StartsWith(format[0],StringComparison.Ordinal) && source.EndsWith(format[1],StringComparison.Ordinal))
     return format[2].Replace("{0}",source.Substring(format[0].Length,length));
   }
   return string.Join(" · ",source.Split(new[]{" · "},StringSplitOptions.None).Select(T));
  }

  void BindLabel(DependencyObject element,DependencyProperty property) {
   var source=element.GetValue(property) as string;
   if(source!=null && translations.ContainsKey(source))
    languageBindings.Add(()=>element.SetValue(property,T(source)));
  }

  // Capture static XAML before inserting model cards or updating live readings.
  void BindLabels(DependencyObject element) {
   BindLabel(element,AutomationProperties.NameProperty);
   BindLabel(element,FrameworkElement.ToolTipProperty);
   if(element is TextBlock)BindLabel(element,TextBlock.TextProperty);
   if(element is ContentControl)BindLabel(element,ContentControl.ContentProperty);
   foreach(var child in LogicalTreeHelper.GetChildren(element).OfType<DependencyObject>())
    BindLabels(child);
  }

  void InitializeLanguage() {
   BindLabels(Window);
   var title=tray.Text;
   languageBindings.Add(()=>tray.Text=T(title));
   foreach(System.Windows.Forms.ToolStripItem item in tray.ContextMenuStrip.Items) {
    var source=item.Text;
    if(!string.IsNullOrEmpty(source))languageBindings.Add(()=>item.Text=T(source));
   }
   var input=Control<ComboBox>("LanguageInput");
   input.SelectedValue=english?"en":"zh-CN";
   ApplyLanguage();
   input.SelectionChanged+=async(s,e)=>{
    if(e.AddedItems.Count==0)return;
    english=Str(((ComboBoxItem)e.AddedItems[0]).Tag)=="en";
    ApplyLanguage();
    SaveWindow();
    toastUntil=DateTime.MinValue;
    modelRenderKey="";
    await Poll();
   };
   Control<Button>("LanguageButton").Click+=(s,e)=>input.SelectedValue=english?"zh-CN":"en";
  }

  void ApplyLanguage() {
   foreach(var update in languageBindings)update();
   Window.Language=System.Windows.Markup.XmlLanguage.GetLanguage(english?"en":"zh-CN");
   Control<Button>("LanguageButton").Content=english?"简体中文":"English";
   Control<Button>("PinButton").ToolTip=T(Window.Topmost?"取消置顶":"置顶桌面卡片");
  }
 }
}
