using DotnetApp.Data;
using DotnetApp.Endpoints;
using DotnetApp.Services;
using Microsoft.EntityFrameworkCore;

var builder = WebApplication.CreateBuilder(args);

// The database: a SQLite file named in appsettings.json
builder.Services.AddDbContext<AppDbContext>(o =>
    o.UseSqlite(builder.Configuration.GetConnectionString("Default")));
builder.Services.AddScoped<IReportService, ReportService>();
builder.Services.AddControllersWithViews();
builder.Services.AddRazorPages();
builder.Services.AddRazorComponents().AddInteractiveServerComponents();

var app = builder.Build();
app.UseStaticFiles();

app.MapGet("/health", () => Results.Ok(new { status = "ok" }));

var api = app.MapGroup("/api");
api.MapGet("/stats", async (IReportService reports) =>
{
    var total = await reports.CountAsync();
    return Results.Ok(new { total });
}).WithName("Stats");

app.MapReportEndpoints();
app.MapControllerRoute("default", "{controller=Home}/{action=Index}/{id?}");
app.MapRazorPages();
app.MapRazorComponents<DotnetApp.Components.App>().AddInteractiveServerRenderMode();
app.Run();
