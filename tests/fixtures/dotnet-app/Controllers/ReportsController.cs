using DotnetApp.Models;
using DotnetApp.Services;
using Microsoft.AspNetCore.Mvc;

namespace DotnetApp.Controllers;

public class ReportsController : Controller
{
    private readonly IReportService _reports;

    public ReportsController(IReportService reports) => _reports = reports;

    public async Task<IActionResult> Index()
    {
        ViewData["Title"] = "Reports";
        return View(await _reports.AllAsync());
    }

    public async Task<IActionResult> Details(int id)
    {
        var report = await _reports.FindAsync(id);
        if (report == null) return NotFound();
        return View(report);
    }

    public IActionResult Create() => View();

    [HttpPost]
    [ValidateAntiForgeryToken]
    public async Task<IActionResult> Create(Report report)
    {
        if (!ModelState.IsValid) return View(report);
        await _reports.AddAsync(report);
        return RedirectToAction(nameof(Index));
    }
}
