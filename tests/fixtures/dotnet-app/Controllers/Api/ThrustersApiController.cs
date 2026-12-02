using DotnetApp.Data;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;

namespace DotnetApp.Controllers.Api;

[ApiController]
[Route("api/thrusters")]
public class ThrustersApiController(AppDbContext db, IConfiguration config) : ControllerBase
{
    [HttpGet]
    public async Task<IActionResult> GetAll() => Ok(await db.Thrusters.ToListAsync());

    [HttpGet("{id:int}")]
    public async Task<IActionResult> Get(int id)
    {
        var t = await db.Thrusters.FindAsync(id);
        return t is null ? NotFound() : Ok(t);
    }

    [HttpDelete("{id:int}")]
    public async Task<IActionResult> Delete(int id)
    {
        var t = await db.Thrusters.FindAsync(id);
        if (t is null) return NotFound();
        db.Thrusters.Remove(t);
        await db.SaveChangesAsync();
        var hook = config["Webhooks:Deleted"];
        using var http = new HttpClient();
        await http.PostAsync("https://hooks.example.com/" + hook, null);
        return NoContent();
    }
}
