using DotnetApp.Data;
using DotnetApp.Models;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.RazorPages;
using Microsoft.EntityFrameworkCore;

namespace DotnetApp.Pages.Thrusters;

public class IndexModel : PageModel
{
    private readonly AppDbContext _db;
    public IndexModel(AppDbContext db) { _db = db; }

    public List<Thruster> Thrusters { get; private set; } = new();

    public async Task OnGetAsync()
    {
        Thrusters = await _db.Thrusters.OrderBy(t => t.Name).ToListAsync();
    }

    public async Task<IActionResult> OnPostDeleteAsync(int id)
    {
        var t = await _db.Thrusters.FindAsync(id);
        if (t != null)
        {
            _db.Thrusters.Remove(t);
            await _db.SaveChangesAsync();
        }
        return RedirectToPage();
    }
}
